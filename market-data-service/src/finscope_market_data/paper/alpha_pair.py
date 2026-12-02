"""Isolated, prospective A03 paper comparison. No broker orders."""

import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field
from ..forecast.trading_calendar import next_session, previous_session
from ..research_fundamentals import FinancialHistory
from .alpha_daily import get, save
from .alpha_tape import RawTape
from .alpha_forward_prices import ForwardTape, extend_panel
from .alpha_trials import Panel, candidates, lot
from .engine import new_book, execute
from .research import DECISION_MODEL, QUANT_EFFORT, invoke_decision

ZONE = ZoneInfo("Asia/Shanghai")
FILE = "a03-research-pair.json"
CAP = 10000
ARMS = ("fixed", "managed")


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    weight: float = Field(gt=0, le=1 / 3, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=1000)


class Allocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=2000)
    targets: list[Target] = Field(max_length=3)


def enroll(root):
    path = root / FILE
    if path.exists():
        return get(path)
    original = get(root / "alpha-daily/2026-12-02.json")
    if not original or "A03" not in original["spec"]["title"]:
        raise ValueError("缺少冻结的 A03 提案")
    now = datetime.now(ZONE)
    pair = dict(
        created=now.isoformat(),
        first=str(next_session(now.date())),
        spec=original["spec"],
        books={k: new_book(CAP) for k in ARMS},
        curve=[],
        plans={},
        status="已开户，等待完整收盘",
    )
    save(path, pair)
    return pair


def shares(pos):
    return sum(n for _, n in pos["lots"])


def value(book):
    return book["cash"] + sum(shares(p) * p["mark"] for p in book["positions"].values())


def market_inputs(root, end, day, spec):
    panel = Panel(root, end)
    if panel.days[-1] != end:
        raise ValueError("指数未更新到上一交易日")
    extend_panel(root, panel, end)
    members = FinancialHistory(root, end, end).industries(end)
    panel.days.append(day)
    panel.build(len(panel.days) - 1, members, set(), None)
    if panel.cover[day][0] < max(30, 0.8 * panel.cover[end][0]):
        raise ValueError("收盘行情覆盖不足，暂缓定单")
    rows, missing = [], []
    tape = ForwardTape(root, RawTape(root, end, end))
    ranked = list(candidates(panel, day, "ai", spec))
    for code, sector, _, signal in ranked:
        price = tape.close(code, end)
        if price is None:
            missing.append(code)
            continue
        if price * lot(code) + 5 <= CAP * 2:
            rows.append(
                dict(code=code, name=panel.names.get(code, code), sector=sector, signal=signal, price=price)
            )
    if tape.errors or (missing and not rows and len(missing) == len(ranked)):
        raise ValueError("候选前收未复权行情不完整，等待重试")
    return rows, panel.index[end]["close"], missing


def constraints(pair, key):
    book = pair["books"][key]
    peak = max([CAP] + [r[key] for r in pair["curve"]])
    halted = any(r.get(key + "Halt") for r in pair["curve"]) or value(book) <= peak * 0.90
    exits = {}
    for c, p in book["positions"].items():
        reason = (
            "组合触及 10% 回撤"
            if halted
            else "持有期满"
            if len(pair["curve"]) - p["start"] >= pair["spec"]["days"]
            else "收盘触及止损"
            if p["mark"] <= p["entry"] * (1 - pair["spec"]["stop"] / 100)
            else ""
        )
        if reason:
            exits[c] = reason
    return halted, exits


def build_block(pair, key, universe, day, ask):
    book = pair["books"][key]
    pos = book["positions"]
    equity = value(book)
    halted, forced = constraints(pair, key)
    rows = {r["code"]: r for r in universe}
    offered = [r for r in universe if r["code"] not in pos and r["price"] * lot(r["code"]) + 5 <= equity / 3][
        :20
    ]
    universe_by_code = {r["code"]: r for r in offered}
    for code, p in pos.items():
        universe_by_code[code] = dict(
            code=code,
            name=p["name"],
            sector=p["sector"],
            price=p["mark"],
            signal=rows.get(code, {}).get("signal", "已持有；今日无正信号"),
        )
    desired = {c: (shares(p), "按原仓持有") for c, p in pos.items() if c not in forced}
    reason = "持仓按原规则延续，空余名额从正分候选依次等额买入"
    state = "固定规则"
    if not halted and key == "fixed":
        sectors = {pos[c]["sector"] for c in desired}
        for r in offered:
            if len(desired) >= 3:
                break
            if r["sector"] not in sectors:
                n = int((equity / 3 - 5) / r["price"] / lot(r["code"])) * lot(r["code"])
                desired[r["code"]] = (n, r["signal"])
                sectors.add(r["sector"])
    elif not halted and key == "managed" and (offered or desired):
        context = dict(
            asOf=day,
            signals=offered,
            positions=pos,
            heldSignals={c: universe_by_code[c] for c in pos},
            mandatoryExit=forced,
            cash=book["cash"],
            equity=equity,
            spec=pair["spec"],
        )
        try:
            decision = ask(
                Allocation,
                "为本地模拟组合设计今天开盘的完整目标持仓，中文解释机会、成本、风险及不交易原因。仅从 signals 和可继续持有的 positions 中选。最多3股，每行业1只，每股权重小数最多0.3333，剩余留现金。未列原持仓将卖出。权重包含预留的买入佣金，最低佣金5元。整手换算、预计成交金额、费用与现金由系统计算，文字只解释选股、目标权重与相应风险，不自行估算股数或余额。"
                + json.dumps(context, ensure_ascii=False),
            )
            allocation = {}
            sectors = set()
            for t in decision.targets:
                r = universe_by_code.get(t.code)
                if not r or t.code in forced or t.code in allocation or r["sector"] in sectors:
                    raise ValueError("标的、强制退出或行业约束不满足")
                unit = lot(t.code)
                allocation[t.code] = (
                    max(0, int((equity * t.weight - 5) / r["price"] / unit)) * unit,
                    t.reason,
                )
                sectors.add(r["sector"])
            desired, reason, state = allocation, decision.reason, "Codex"
        except Exception as e:
            reason = f"模型未形成合规方案（{type(e).__name__}），维持原持仓并执行强制风控"
            state = "降级"
    elif key == "managed" or halted:
        state = "风控规则" if halted else "无可配置标的"
        reason = "账户触及回撤上限" if halted else "没有可负担候选或可继续配置持仓"
    orders = []
    for c in dict.fromkeys([*pos, *desired]):
        p = pos.get(c)
        n = shares(p) if p else 0
        target, note = desired.get(c, (0, forced.get(c, reason)))
        delta = target - n
        if not delta:
            continue
        r = universe_by_code[c]
        orders.append(
            dict(
                code=c,
                name=r["name"],
                sector=r["sector"],
                side="SELL" if delta < 0 else "BUY",
                maxShares=abs(delta),
                budget=max(0, equity / 3 - (n * r["price"])),
                available=day + "T09:30",
                note=note,
            )
        )
    orders.sort(key=lambda o: o["side"] == "BUY")
    return dict(
        orders=orders,
        reason=reason,
        state=state,
        **(dict(model=DECISION_MODEL, reasoningEffort=QUANT_EFFORT) if state == "Codex" else {}),
        equity=equity,
        age=len(pair["curve"]),
        targets={c: n for c, (n, _) in desired.items()},
        book=deepcopy(book),
    )


def prepare(root, pair, end, day, preview=False, ask=invoke_decision):
    universe, index, missing = market_inputs(root, end, day, pair["spec"])
    plan = dict(
        day=day, asOf=end, index=index, candidates=universe[:30], count=len(universe), status="已冻结",
        priceBasis="RAW_FIRST_5M", missingRawClose=missing,
    )
    plan["arms"] = {k: build_block(pair, k, universe, day, ask) for k in ARMS}
    at = datetime.now(ZONE)
    plan["frozen"] = at.isoformat()
    if preview:
        plan["status"] = "演练 · 无委托执行"
        pair["preview"] = plan
    elif plan["frozen"] < day + "T09:30" and day >= pair["first"]:
        pair["plans"][day] = plan
        pair["status"] = "盘前方案已冻结"
    save(root / FILE, pair)


def match_book(block, bars, day):
    book = deepcopy(block["book"])
    events = []
    for order in block["orders"]:
        o = dict(order)
        code = o["code"]
        pos = book["positions"].get(code)
        b = bars.get(code)
        reason = None
        if not b or getattr(b, "estimated_volume", False):
            reason = "缺少可信首根分钟线"
        elif o["side"] == "BUY":
            if not pos and (
                len(book["positions"]) >= 3
                or any(p["sector"] == o["sector"] for p in book["positions"].values())
            ):
                reason = "退出未完成或行业名额已占用"
            o["budget"] = min(o["budget"], max(0, block["equity"] / 3 - (shares(pos) * b.open if pos else 0)))
        e = (
            dict(o, action="未成交", reason=reason)
            if reason
            else execute(book, o, b, datetime.fromisoformat(day + "T09:35"))
        )
        if o["side"] == "BUY" and e["action"] == "成交":
            p = book["positions"][code]
            p.update(
                start=pos["start"] if pos else block["age"],
                sector=o["sector"],
                name=o["name"],
                mark=e["price"],
                entry=p["cost"] / shares(p),
            )
        events.append(e)
    return dict(book=book, events=events)


async def opening(root, pair, paper, now):
    day = now.date().isoformat()
    plan = pair["plans"].get(day)
    if not plan or "execution" in plan or not (now.hour == 9 and 35 <= now.minute < 40):
        return
    codes = {o["code"] for b in plan["arms"].values() for o in b["orders"]}
    panels = await paper.panel(sorted(codes)) if codes else {}
    bars = {
        c: b
        for c, seq in panels.items()
        for b in seq
        if b.observed_at.astimezone(ZONE).strftime("%Y-%m-%dT%H:%M") == day + "T09:35"
    }
    stamp = datetime.now(ZONE)
    if (
        stamp.date() != now.date()
        or stamp.hour != 9
        or stamp.minute >= 40
        or (stamp.minute < 39 and len(bars) < len(codes))
    ):
        return
    plan["execution"] = {k: match_book(plan["arms"][k], bars, day) for k in ARMS}
    plan.update(status="已撮合", matched=stamp.isoformat())
    pair["status"] = "开盘已撮合，等待收盘估值"
    pair["books"] = {k: v["book"] for k, v in plan["execution"].items()}
    save(root / FILE, pair)


def rolling(pair, row):
    from calendar import monthrange

    d = date.fromisoformat(row["day"])
    boundary = d.replace(year=d.year - 1, day=min(d.day, monthrange(d.year - 1, d.month)[1])).isoformat()
    base = next((v for v in reversed(pair["curve"]) if v["day"] <= boundary), None)
    if base is None:
        if boundary < pair["created"][:10]:
            return None
        base = {"fixed": CAP, "managed": CAP, "index": pair["indexBase"]}
    return {k: 100 * (row[k] / base[k] - row["index"] / base["index"]) for k in ARMS}


def close(root, pair, end):
    cutoff = pair["curve"][-1]["day"] if pair["curve"] else pair["created"][:10]
    if cutoff >= end:
        return
    panel = Panel(root, end)
    if panel.days[-1] != end:
        raise ValueError("指数估值缺失")
    tape = RawTape(root, cutoff, end)
    for d in panel.days:
        if d <= cutoff or d < pair["first"]:
            continue
        prior = pair["curve"][-1] if pair["curve"] else {}
        plan = pair["plans"].setdefault(d, dict(day=d, status="未定单"))
        if not plan.get("execution"):
            plan["status"] = "漏跑 · 未补单"
        row = dict(day=d, index=panel.index[d]["close"])
        pair.setdefault("indexBase", panel.index[panel.days[panel.days.index(d) - 1]]["close"])
        contributions = {}
        for k, book in pair["books"].items():
            row[k + "Stale"] = []
            for c, p in book["positions"].items():
                raw = tape.close(c, d)
                if raw is not None:
                    p["mark"] = raw
                else:
                    row[k + "Stale"].append(c)
            marks = {c: round(shares(p) * p["mark"], 2) for c, p in book["positions"].items()}
            before = prior.get(k + "Marks", {})
            amounts = {c: marks.get(c, 0) - before.get(c, 0) for c in set(marks) | set(before)}
            for e in plan.get("execution", {}).get(k, {}).get("events", []):
                if e.get("action") == "成交":
                    c = e["code"]
                    gross = round(e["quantity"] * e["price"], 2)
                    amounts[c] = amounts.get(c, 0) + (gross if e["side"] == "SELL" else -gross) - e["fee"]
            for c, amount in amounts.items():
                contributions[c] = contributions.get(c, 0) + amount * (1 if k == "managed" else -1)
            row[k + "Marks"] = marks
            row[k] = round(value(book), 2)
            row[k + "Halt"] = bool(prior.get(k + "Halt")) or row[k] <= 0.9 * max(
                [CAP] + [v[k] for v in pair["curve"]]
            )
            row[k + "Fees"] = book["fees"]
        row["gap"] = round(row["managed"] - row["fixed"], 2)
        row["change"] = round(row["gap"] - prior.get("gap", 0), 2)
        row["contributions"] = {
            c: round(v, 2) for c, v in sorted(contributions.items(), key=lambda entry: -abs(entry[1]))
        }
        row["rolling"] = rolling(pair, row)
        pair["curve"].append(row)
    save(root / FILE, pair)


async def maintain(root, paper, stop):
    root = Path(root)
    path = root / FILE
    while not stop.is_set():
        delay = 45
        if path.is_file():
            now = datetime.now(ZONE)
            today = now.date()
            pair = get(path)
            try:
                if now.hour == 9 and 35 <= now.minute < 40:
                    await opening(root, pair, paper, now)
                    delay = 10
                elif now.hour >= 21 or now.hour < 9 or (now.hour == 9 and now.minute < 10):
                    end = previous_session(today + timedelta(days=int(now.hour >= 21)))
                    future = next_session(end) if end else None
                    if future and str(future) >= pair["first"] and str(future) not in pair["plans"]:
                        await asyncio.to_thread(close, root, pair, str(end))
                        await asyncio.to_thread(prepare, root, pair, str(end), str(future))
            except Exception as exc:
                pair["status"] = f"{now.isoformat(timespec='minutes')} 等待重试 · {type(exc).__name__}"
                save(path, pair)
                logging.getLogger(__name__).warning("A03 paired simulation: %s", type(exc).__name__)
                delay = 15 if now.hour == 9 else 600
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass


if __name__ == "__main__":
    root = Path("data")
    pair = enroll(root)
    if not pair.get("preview"):
        end = previous_session(datetime.now(ZONE).date())
        prepare(root, pair, str(end), str(next_session(end)), preview=True)
