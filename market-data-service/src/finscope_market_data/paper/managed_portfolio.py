"""Persist portfolio policies, replay frozen sources and operate funded master accounts."""

import asyncio
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
import json
import logging
from types import SimpleNamespace

from fastapi import HTTPException

from .analysis import frames
from . import classic_universe, decision_inputs, desk_replay, portfolio_evaluation as ev, portfolio_signals, portfolio_orders
from .engine import INTERVAL, SHANGHAI, money
from .managed_engine import PortfolioSpec, advance, initial, make_plan, queue_exits
from .managed_decision import decide
from . import strategy_ledger as sleeves, capital_attribution
from . import portfolio_factor_model as factors

log = logging.getLogger(__name__)

SCHEMA = portfolio_orders.SCHEMA + """
CREATE TABLE IF NOT EXISTS portfolio_policy (
    id INTEGER PRIMARY KEY, definition TEXT NOT NULL UNIQUE, history TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS portfolio_account (
    id INTEGER PRIMARY KEY, state TEXT NOT NULL, lifecycle TEXT NOT NULL, started TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS portfolio_fill (
    id INTEGER NOT NULL, at TEXT NOT NULL, code TEXT NOT NULL, trade TEXT NOT NULL, PRIMARY KEY(id,at,code));
CREATE TABLE IF NOT EXISTS portfolio_close (
    id INTEGER NOT NULL, at TEXT NOT NULL, point TEXT NOT NULL, PRIMARY KEY(id,at));
"""


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    )


def snapshot(state, spec):
    book = state["book"]
    holdings = {}
    for c in set(book["positions"]) | set(state["targets"]):
        held = desk_replay.shares(book, c)
        holdings[c] = dict(
            shares=held,
            value=money(held * state["marks"].get(c, 0)),
            target=state["targets"].get(c),
            sources=state["owners"].get(c, {}),
        )
    return dict(
        at=state["last"],
        planAt=state["planAt"],
        reason=state["reason"],
        equity=book["equity"],
        cash=book["cash"],
        receivable=book.get("dividendReceivable", 0),
        fees=book["fees"],
        fills=book["fills"],
        net=book["equity"] / spec.policy.capital - 1,
        holdings=holdings,
        orders=state["orders"],
        lastOrders=state.get("lastOrders", []),
        trades=state["latestFills"],
        sourceFees=state["sourceFees"],
        capitalLedger=sleeves.close_summary(state),
        risk=state.get("risk"),
        memberIntents={v: {k: val for k, val in mem["intent"].items() if k in ("at", "expires", "reason")}
                       for v, mem in state.get("memberMemory", {}).items() if mem.get("intent")},
    )


def close_point(state, spec, inputs):
    book, day = state["book"], state["last"][:10]
    previous = state.get("benchmarkAt")
    closes, actions = inputs["closes"], inputs["actions"]
    value = state.get("benchmarkEquity", spec.policy.capital)
    if previous:
        weights = state["benchmarkWeights"]
        valid = (
            ev.adjacent(previous, day)
            and previous in closes
            and all(
                c in closes[previous] and c in closes[day] and c not in actions[day]
                for c in weights
            )
        )
        value = (
            value
            * (
                1
                + sum(
                    w * (closes[day][c] / closes[previous][c] - 1)
                    for c, w in weights.items()
                )
            )
            if valid and value is not None
            else None
        )
    pool = inputs["pool"]
    state["benchmarkWeights"] = (
        (dict.fromkeys(pool, 1 / len(pool)) if pool else {})
        if spec.policy.benchmark == "POOL"
        else {
            c: w
            for c, w in state["signals"].get(str(spec.policy.version), {}).items()
            if w > 0 and c in inputs["member_pools"][str(spec.policy.version)]
        }
    )
    state["benchmarkAt"], state["benchmarkEquity"] = day, value
    weights = {c: desk_replay.shares(book, c)*state["marks"][c]/book["equity"]
               for c in book["positions"] if desk_replay.shares(book,c)}
    sectors = (state.get("decisionInput") or {}).get("sectors", {})
    if state["benchmarkWeights"].keys() - sectors.keys():
        sectors = ev.sectors_as_of(inputs["path"], day, weights.keys() | state["benchmarkWeights"].keys())
    attribution = capital_attribution.link(state, spec, inputs, state["benchmarkWeights"], sectors, weights)
    context = state.pop("decisionInput", None)
    return dict(
        day=day,
        decisionReady=context is not None,
        capitalLedger=sleeves.close_summary(state),
        performance=attribution,
        decisionInput=context,
        closingWeights=weights,
        equity=book["equity"],
        benchmark=money(value) if value is not None else None,
        cash=book["cash"],
        fees=book["fees"],
        fills=book["fills"],
    )


def historic_signals(source):
    history = source["history"]
    changes = defaultdict(list)
    for d in history["decisions"]:
        if not d.get("skipped"):
            changes[d["at"]].append(("set", d["targets"]))
    for at, exits in desk_replay.risk_exits(history).items():
        for code, origin in exits.items():
            changes[at].append(("exit", (code, origin)))
    return changes


def rule_inputs(lab, sources):
    streams = {}
    with lab.db() as db:
        rules = {str(s["version"]): lab.spec(db, s["version"]).rule for s in sources}
    panels = {}
    for s in sources:
        v = str(s["version"])
        if not rules[v].recipe or not rules[v].code:
            raise ValueError(f"策略 #{v} 缺少可执行的归档规则")
        panel = {}
        for digest in s["history"]["classicSnapshots"]:
            if digest not in panels:
                panels[digest] = lab.jobs.read_panel(digest, daily_window=True)
            panel.update(panels[digest])
        streams[v] = (rules[v], s["history"]["universeTimeline"], frames(panel))
    return streams


def rerun_members(lab, streams, state, at):
    for v, (rule, timeline, stream) in streams.items():
        for when, panel in stream:
            if when >= at:
                break
        else:
            raise ValueError(f"策略 #{v} 缺少 {at} 的归档行情")
        if when != at:
            raise ValueError(f"策略 #{v} 在 {at} 的行情时点不一致")
        entry = classic_universe.as_of(timeline, at)
        codes = set((entry or {}).get("codes", [])) | set(state["book"]["positions"])
        history = {c: panel[c] for c in codes if c in panel}
        portfolio_signals.produce(lab, v, rule, entry, history, state, at, lambda: at, historical=True)
        portfolio_signals.publish(state, v, at)
    queue_exits(state, at.isoformat())


def replay(lab, spec):
    sources = [desk_replay.load(lab, int(v)) for v in spec.budgets()]
    common = set.intersection(*(set(s["frames"]) for s in sources))
    if not common:
        raise ValueError("成员策略没有共同的回测时段")
    codes = set().union(*(set(b) for s in sources for b in s["frames"].values()))
    closes, actions, volumes = ev.sessions(sources, codes)
    state, curve, trades = initial(spec), [], []
    journal = {}
    streams = rule_inputs(lab, sources) if spec.historyMode == "RULES" else None
    state.update(initialCapital=spec.policy.capital, memberCapitalContext=True)
    changes = {} if streams else {str(s["version"]): historic_signals(s) for s in sources}
    last_at = max(common)
    times = sorted(
        common | {at for events in changes.values() for at in events if at <= last_at}
    )
    last_selection = {}
    for at in times:
        for v, events in changes.items():
            for kind, value in events.get(at, []):
                if kind == "set":
                    state["signals"][v] = dict(value)
                    state.setdefault("memberExits", {})[v] = []
                    last_selection[v] = at
                    state.setdefault("signalTimes", {})[v] = at
                elif v in last_selection and last_selection[v] <= value[1]:
                    state["signals"][v].pop(value[0], None)
                    state.setdefault("memberExits", {}).setdefault(v, []).append(value[0])
        if at not in common:
            continue
        bars = {c: b for s in sources for c, b in s["frames"][at].items()}
        inputs = None
        if at[11:16] == "15:00":
            end = datetime.fromisoformat(at)
            member_pools = {
                str(s["version"]): set(
                    (
                        classic_universe.as_of(s["history"]["universeTimeline"], end)
                        or {}
                    ).get("codes", [])
                )
                for s in sources
            }
            inputs = dict(
                pool=set().union(*member_pools.values()),
                member_pools=member_pools,
                closes=closes,
                actions=actions,
                volumes=volumes,
                path=lab.path, store=getattr(lab, "index_store", None),
            )
        prior_orders = state["orders"]
        trades.extend(advance(state, spec, at, bars, close_inputs=None if streams else inputs))
        if streams:
            rerun_members(lab, streams, state, datetime.fromisoformat(at))
            if inputs:
                state["reason"] = make_plan(state, spec, at, **inputs)
        for order in prior_orders + state["orders"]:
            journal[(order["planAt"], order["code"])] = order
        if inputs:
            curve.append(close_point(state, spec, inputs))
    if not curve or set(state.get("signalTimes", {})) != set(spec.budgets()):
        raise ValueError("共同区间缺少完整收盘或成员策略目标")
    return dict(snapshot=snapshot(state, spec), curve=curve, trades=trades, orderJournal=list(journal.values()))


def capital_preview(lab, query):
    policy = query.model_copy(update={"mode": "portfolio"})
    spec = PortfolioSpec(name="历史配置预览", policy=policy, capitalPolicy={"method": "FIXED", "window": policy.riskDays})
    result = replay(lab, spec)
    curve = [{k: p[k] for k in ("day", "equity", "capitalLedger", "performance")} for p in result["curve"]]
    codes = {event["code"] for p in curve for event in p["capitalLedger"]["events"] if "code" in event}
    return dict(curve=curve, codes=sorted(codes), snapshot={"capitalLedger": result["snapshot"]["capitalLedger"]},
                stockNames=lab.name_lookup(sorted(codes)) if codes and lab.name_lookup else {})


def list_saved(lab):
    with lab.db() as db:
        rows = db.execute("""SELECT p.id,p.definition,p.history IS NOT NULL tested,a.lifecycle,a.status
            FROM portfolio_policy p LEFT JOIN portfolio_account a USING(id) ORDER BY p.id DESC""")
        return [
            dict(
                id=r["id"],
                spec=json.loads(r["definition"]),
                tested=bool(r["tested"]),
                lifecycle=r["lifecycle"],
                status=r["status"],
            )
            for r in rows
        ]


def save(lab, spec, now):
    if spec.investment:
        versions = set()
        for v in spec.investment.forecast.views:
            if not v.formedAt:
                raise ValueError("组合观点须填写形成时间、生效日和最后有效日")
            identity = (v.asset, v.relativeTo, v.effective, v.formedAt)
            if identity in versions:
                raise ValueError("同一标的组合的观点版本时间重复")
            versions.add(identity)
    data = spec.model_dump()
    if spec.historyMode == "FROZEN":
        data.pop("historyMode")
    if spec.investment is None:
        data.pop("investment")
    if spec.capitalPolicy is None:
        data.pop("capitalPolicy")
    if not spec.policy.industryCaps:
        data["policy"].pop("industryCaps")
    if spec.policy.riskModel == "SHRINK_V1":
        # Preserve the unique identity of policies saved before model selection.
        data["policy"].pop("riskModel")
    definition = encode(data)
    with lab.db() as db:
        for version in spec.budgets():
            desk_replay.walk_forward.source(db, int(version))
        db.execute(
            "INSERT OR IGNORE INTO portfolio_policy(definition,created) VALUES(?,?)",
            (definition, now.isoformat()),
        )
        return dict(
            id=db.execute(
                "SELECT id FROM portfolio_policy WHERE definition=?", (definition,)
            ).fetchone()[0]
        )


def policy(db, pid):
    row = db.execute("SELECT * FROM portfolio_policy WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise HTTPException(404, "组合不存在")
    return row, PortfolioSpec.model_validate_json(row["definition"])


_replays = ThreadPoolExecutor(max_workers=1, thread_name_prefix="portfolio-replay")
_replay_lock = Lock()
_replay_status = {}


def request_backtest(lab, pid):
    with lab.db() as db:
        row, spec = policy(db, pid)
    if spec.historyMode != "RULES" or row["history"]:
        return backtest(lab, pid)
    key = (lab.path, pid)

    def run():
        try:
            backtest(lab, pid)
        except Exception as exc:
            log.exception("组合 %s 规则回测失败", pid)
            _replay_status[key] = str(exc) if isinstance(exc, ValueError) else "规则回测失败，请检查归档行情和本机策略运行环境"
        else:
            _replay_status.pop(key, None)

    with _replay_lock:
        if _replay_status.get(key) != "RUNNING":
            _replay_status[key] = "RUNNING"
            _replays.submit(run)
    return read(lab, pid)


def read(lab, pid):
    replay_status = _replay_status.get((lab.path, pid))
    with lab.db() as db:
        row, spec = policy(db, pid)
        a = db.execute("SELECT * FROM portfolio_account WHERE id=?", (pid,)).fetchone()
        history = json.loads(row["history"]) if row["history"] else None
        if history:
            history.pop("trades", None)
        account = None
        if a:
            curve = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT point FROM portfolio_close WHERE id=? ORDER BY at", (pid,)
                )
            ]
            account = dict(
                snapshot=snapshot(json.loads(a["state"]), spec),
                curve=curve,
                revision=a["revision"],
                lifecycle=a["lifecycle"],
                started=a["started"],
                status=a["status"],
            )
        for run in (history, account):
            if run:
                for point in run["curve"]:
                    point.pop("decisionInput", None)
                    point.pop("closingWeights", None)
        codes = {
            c for run in (account, history) if run for c in run["snapshot"]["holdings"]
        }
        for run in (account, history):
            if run:
                risk = run["snapshot"].get("risk") or {}
                codes.update((risk.get("forecast") or {}).get("annual", {}))
        codes.update(
            t["code"]
            for run in (account, history)
            if run
            for t in run["snapshot"]["trades"]
        )
        for run in (account, history):
            if run:
                for point in run["curve"]:
                    codes.update(event["code"] for event in (point.get("capitalLedger") or {}).get("events", []) if "code" in event)
        if spec.investment:
            for view in spec.investment.forecast.views:
                codes.add(view.asset)
                if view.relativeTo:
                    codes.add(view.relativeTo)
        # Kept for clients which display the separate comparison accounts.
        ids = list(spec.budgets())
        slots = ",".join("?" for _ in ids)
        members = {str(r["id"]): r["lifecycle"] for r in db.execute(
            f"SELECT id,lifecycle FROM paper_account WHERE id IN ({slots})", ids)}
        return dict(
            replayStatus=replay_status if not history else None,
            memberState={v: members.get(v, "UNDEPLOYED") for v in spec.budgets()},
            id=pid,
            spec=spec.model_dump(),
            history=history,
            account=account,
            stockNames=lab.name_lookup(sorted(codes))
            if codes and lab.name_lookup
            else {},
        )


class RiskTrial(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    source: Literal["history", "account"]
    day: date
    industryCaps: desk_replay.IndustryCaps | None = None
    stockCap: float | None = Field(default=None, gt=0, le=1)
    industryCap: float | None = Field(default=None, gt=0, le=1)
    riskCap: float | None = Field(default=None, gt=0, le=2)


def risk_trial(lab, pid, query):
    day = query.day.isoformat()
    with lab.db() as db:
        row, spec = policy(db, pid)
        if query.source == "history":
            if not row["history"]:
                raise ValueError("请先运行组合回测")
            history = json.loads(row["history"])
            curve = history["curve"]
            trades = history["trades"]
        else:
            curve = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT point FROM portfolio_close WHERE id=? AND at>=? ORDER BY at LIMIT 2",
                    (pid, day),
                )
            ]
            trades = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT trade FROM portfolio_fill WHERE id=? AND json_extract(trade,'$.planAt') LIKE ? ORDER BY at,code",
                    (pid, day + "T%"),
                )
            ]
    point = next((p for p in curve if p["day"] == day), None)
    if not point:
        raise ValueError("所选日期没有组合收盘记录")
    if query.source == "history" and "decisionReady" not in point:
        # Reconstruct old immutable backtests only from their original frozen tape.
        rebuilt = replay(lab, spec)
        same_book = [
            (p["day"], p["equity"], p["cash"], p["fees"], p["fills"]) for p in curve
        ]
        if same_book != [
            (p["day"], p["equity"], p["cash"], p["fees"], p["fills"])
            for p in rebuilt["curve"]
        ]:
            raise ValueError("旧账本与冻结行情重算不一致，无法还原这一决策")
        curve, trades = rebuilt["curve"], rebuilt["trades"]
        point = next(p for p in curve if p["day"] == day)
    context = point.get("decisionInput")
    if context is None:
        raise ValueError("该日尚无可还原的收盘配置")
    changes = query.model_dump(exclude={"day", "source"}, exclude_none=True)
    trial = spec.model_copy(update={"policy": spec.policy.model_copy(update=changes)})
    decision = decide(context, trial)
    following = next((p for p in curve if p["day"] > day), None)
    realized = None
    if (
        following
        and ev.adjacent(day, following["day"])
        and "closingWeights" in following
    ):
        realized = dict(
            day=following["day"],
            risk=factors.estimate(
                following["closingWeights"],
                context["covariance"],
                context["tilt"],
                context["model"],
            ),
        )
    confirmed = [t for t in trades if (t.get("planAt") or "")[:10] == day]
    changed = any(getattr(spec.policy, k) != v for k, v in changes.items())
    return dict(
        **decision,
        trial=changed,
        nextClose=realized,
        trades=confirmed,
        baseline=decide(context, spec) if changed else None,
    )


def backtest(lab, pid):
    with lab.db() as db:
        row, spec = policy(db, pid)
    archived = json.loads(row["history"]) if row["history"] else None
    if archived is None or not archived["snapshot"].get("capitalLedger"):
        result = replay(lab, spec)
        if archived is not None:
            signature = lambda run: [(p["day"], p["equity"], p.get("fees"), p.get("fills")) for p in run["curve"]]
            if signature(archived) != signature(result) or archived.get("trades") != result["trades"]:
                raise ValueError("原冻结回测与当前重放不一致，请另存新政策后回测以保留原始记录")
        orders = result.pop("orderJournal")
        with lab.db() as db:
            changed = db.execute(
                "UPDATE portfolio_policy SET history=? WHERE id=? AND history IS ?",
                (encode(result), pid, row["history"]),
            )
            if changed.rowcount:
                portfolio_orders.store(db, pid, "history", orders)
    return read(lab, pid)


def control(lab, pid, action, now):
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row, spec = policy(db, pid)
        account = db.execute(
            "SELECT * FROM portfolio_account WHERE id=?", (pid,)
        ).fetchone()
        if account and account["lifecycle"]=="STOPPED":
            if action!="stop":
                raise ValueError("已停止的组合不能恢复")
            return {"id":pid,"lifecycle":"STOPPED"}
        if action in ("pause","stop"):
            if not account:
                raise ValueError("组合尚未启动")
            state = json.loads(account["state"])
            for order in state["orders"]:
                order.update(status="已撤销", reason="组合模拟已暂停", updated=now.isoformat())
                portfolio_orders.replace_latest(state, order)
            portfolio_orders.store(db, pid, "account", state["orders"])
            state["orders"] = []
            db.execute(
                "UPDATE portfolio_account SET lifecycle=?,state=?,status=?,revision=revision+1 WHERE id=?",
                ("STOPPED" if action=="stop" else "PAUSED",encode(state),"已停止" if action=="stop" else "已暂停，待执行委托已撤销", pid),
            )
        elif not account or account["lifecycle"] != "RUNNING":
            if not row["history"]:
                raise ValueError("请先完成此配置的历史回测")
            state = json.loads(account["state"]) if account else initial(spec)
            state["eligibleAfter"] = now.isoformat()
            state["signals"] = {}
            state.pop("memberMemory", None)
            state.pop("signalCursor", None)
            db.execute(
                """INSERT INTO portfolio_account(id,state,lifecycle,started,status) VALUES(?,?,'RUNNING',?,'等待下一根行情')
                          ON CONFLICT(id) DO UPDATE SET state=excluded.state,lifecycle='RUNNING',status=excluded.status,
                          revision=portfolio_account.revision+1""",
                (pid, encode(state), now.isoformat()),
            )
    return read(lab, pid)


def running(lab):
    with lab.db() as db:
        return [
            (
                r["id"],
                r["revision"],
                r["started"],
                PortfolioSpec.model_validate_json(r["definition"]),
                json.loads(r["state"]),
            )
            for r in db.execute("""SELECT a.*,p.definition FROM portfolio_account a JOIN portfolio_policy p USING(id)
                                       WHERE a.lifecycle='RUNNING'""")
        ]


async def live_sample(lab, pool, bars_by_code, state, end):
    day = end.date().isoformat()
    since = end.replace(tzinfo=None) - timedelta(days=130)
    closes, actions, volumes = (
        defaultdict(dict),
        defaultdict(set),
        defaultdict(lambda: defaultdict(list)),
    )

    async def fetch(c):
        past = await asyncio.to_thread(
            lab.datasets.bars, c, end.replace(tzinfo=None), since=since
        )
        rows = {b.ended_at: b for b in past}
        for b in bars_by_code.get(c, []):
            if b.observed_at <= end:
                rows[b.observed_at.replace(tzinfo=None)] = b
        if not rows:
            return
        events = await lab.action_events(c, min(rows).date(), end.date())
        if events is None:
            return
        for e in events:
            actions[e["ex_date"]].add(c)
        for dt, b in sorted(rows.items()):
            d, t = str(dt.date()), dt.strftime("%H:%M")
            if t == "15:00" and b.close > 0:
                closes[d][c] = b.close
            if (
                t in ev.SLOTS
                and b.volume is not None
                and not getattr(b, "estimated_volume", False)
            ):
                volumes[c][d].append(b.volume)

    await asyncio.gather(*(fetch(c) for c in pool | set(state["book"]["positions"])))
    closes.setdefault(day, {})
    return dict(
        pool=pool, closes=closes, actions=actions, volumes=volumes, path=lab.path, store=getattr(lab, "index_store", None)
    )


async def live_tick(lab, row, data, now, timelines, rules):
    pid, revision, started, spec, state = row

    def status(message):
        with lab.db() as db:
            db.execute(
                "UPDATE portfolio_account SET status=? WHERE id=? AND revision=?",
                (message, pid, revision),
            )

    entries_now = portfolio_signals.entries(spec, rules, timelines, now)
    subscribed = set(state["book"]["positions"]) | {o["code"] for o in state["orders"]}
    for entry in entries_now.values():
        subscribed.update((entry or {}).get("codes", []))
    for entry in portfolio_signals.entries(spec, rules, timelines, now - INTERVAL).values():
        subscribed.update((entry or {}).get("codes", []))
    cutoff = now - timedelta(seconds=3)
    histories = {
        c: [b for b in rows if b.observed_at <= cutoff]
        for c, rows in data.items()
        if c in subscribed and isinstance(rows, list)
    }
    end = max((h[-1].observed_at for h in histories.values() if h), default=None)
    if not end or now - end > INTERVAL:
        status("等待最新五分钟行情")
        return
    end = end.astimezone(SHANGHAI)
    at = end.isoformat()
    if at <= max(state["last"] or "", state["eligibleAfter"]):
        return
    entries = portfolio_signals.entries(spec, rules, timelines, end)
    member_pools = {v: set((entry or {}).get("codes", [])) for v, entry in entries.items()}
    book = state["book"]
    pool = set().union(*member_pools.values())
    needed = pool | set(book["positions"]) | {o["code"] for o in state["orders"]}
    if decision_inputs.waiting_for_recovery((data.get(c) for c in needed), end, now):
        status("部分行情源不可用，等待本轮恢复")
        return
    histories = {
        c: h
        for c, h in histories.items()
        if c in needed and h and h[-1].observed_at == end
    }
    histories = await lab.forward_actions(histories, book, started, end)
    bars = {
        c: SimpleNamespace(
            open=h[-1].open,
            high=h[-1].high,
            low=h[-1].low,
            close=h[-1].close,
            volume=h[-1].volume,
            estimated=getattr(h[-1], "estimated_volume", False),
            actions=getattr(h[-1], "actions", []),
        )
        for c, h in histories.items()
    }
    if not bars:
        status("等待可用行情")
        return
    book.setdefault("lastObserved", {}).update({c: at for c in bars})
    inputs = (
        await live_sample(lab, pool, histories, state, end)
        if at[11:16] == "15:00"
        else None
    )
    if inputs:
        inputs["member_pools"] = member_pools
        inputs["closes"][at[:10]] = {
            c: b.close for c, b in bars.items() if c in inputs["closes"][at[:10]]
        }
    prior_orders = state["orders"]
    fills = advance(state, spec, at, bars)
    await portfolio_signals.refresh(lab, spec, rules, entries, histories, state, end, lambda: datetime.now(SHANGHAI))
    queue_exits(state, at)
    if inputs:
        state["reason"] = make_plan(state, spec, at, **inputs)
    point = close_point(state, spec, inputs) if inputs else None
    with lab.db() as db:
        changed = db.execute(
            """UPDATE portfolio_account SET state=?,revision=revision+1,status=?
            WHERE id=? AND revision=? AND lifecycle='RUNNING'""",
            (encode(state), state["reason"], pid, revision),
        )
        if changed.rowcount:
            portfolio_orders.store(db, pid, "account", prior_orders + state["orders"])
            db.executemany(
                "INSERT INTO portfolio_fill VALUES(?,?,?,?)",
                [(pid, at, t["code"], encode(t)) for t in fills],
            )
        if changed.rowcount and point:
            db.execute(
                "INSERT INTO portfolio_close VALUES(?,?,?)", (pid, at, encode(point))
            )


async def update_accounts(lab, rows, data, now, timelines, rules):
    for row in rows:
        try:
            await live_tick(lab, row, data, now, timelines, rules)
        except Exception:
            log.exception("组合 %s 本时点运行失败", row[0])
            with lab.db() as db:
                db.execute(
                    "UPDATE portfolio_account SET status=? WHERE id=? AND revision=?",
                    ("本时点运行失败，等待重试", row[0], row[1]),
                )
