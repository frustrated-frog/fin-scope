"""Frozen stock sleeves, independent cash ledgers and a chronologically calibrated control."""

from copy import deepcopy
from datetime import date, datetime, timedelta
from statistics import fmean
import json

from fastapi import HTTPException
from . import classic_study, classic_universe, performance
from .analysis import frames
from .autonomous_quant import fingerprint
from .capital_policy import POLICY_VERSION, ManagedSelection, as_of, market_series, timing
from .classic_recipe import Recipe
from .engine import ENGINE, SHANGHAI, new_book

SOURCE_ENGINE = ENGINE + "-classic-v2"
METHOD_NAMES = {"TREND": "趋势", "VOLATILITY": "波动率", "BREADTH": "市场宽度"}
LEG_NAMES = {"DYNAMIC": "动态仓位", "MATCHED": "匹配固定仓位", "FIXED": "原始固定上限"}


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paper_capital_study(
        id INTEGER PRIMARY KEY, signature TEXT NOT NULL UNIQUE, version INTEGER NOT NULL, method TEXT NOT NULL,
        created TEXT NOT NULL, report TEXT NOT NULL, market TEXT NOT NULL, archives TEXT NOT NULL)""")


def catalog(lab):
    with lab.db() as db:
        schema(db)
        sources = [
            dict(r)
            for r in db.execute(
                """SELECT id, json_extract(spec,'$.rule.name') name,
            json_extract(history,'$.firstDay') first, json_extract(history,'$.lastDay') last,
            json_extract(history,'$.days') days, json_extract(spec,'$.capital') capital
            FROM paper_version WHERE json_extract(history,'$.engine')=? ORDER BY id""",
                (SOURCE_ENGINE,),
            )
        ]
        studies = [
            dict(r)
            for r in db.execute(
                "SELECT id,version,method,created FROM paper_capital_study ORDER BY id DESC LIMIT 100"
            )
        ]
    return dict(sources=sources, studies=studies)


def source(db, version):
    row = db.execute("SELECT spec,history FROM paper_version WHERE id=?", (version,)).fetchone()
    if not row:
        raise HTTPException(404, "找不到原始策略")
    spec, history = map(json.loads, row)
    if history.get("engine") != SOURCE_ENGINE or not history.get("classicSnapshots"):
        raise ValueError("请选择已保存逐期选股结果及可执行行情快照的经典策略")
    return spec, history


class FrozenSelection:
    def __init__(self, history):
        self.decisions = {item["at"]: item for item in history["decisions"]}
        # The original signal scores set the execution priority when cash is scarce.
        self.scores = {p["at"]: {c: leg["score"] for c, leg in p["legs"].items()} for p in history["plans"]}

    def decide(self, histories, book, at, equity):
        key = at.isoformat()
        if key in self.decisions:
            book.setdefault("strategyState", {})["selection"] = {
                k: v for k, v in self.decisions[key].items() if k not in ("base", "knownAt")
            }
        return {}, self.scores.get(key, {})


def calibrate(tape, days, series, method):
    # Match time-weighted *target* exposure subject to each selection's ceiling.
    # Skipped signals retain the preceding valid target, including cash.
    by_day = {at[:10]: selection for at, selection in tape.decisions.items()}
    ceilings, targets = [], []
    ceiling = target = 0.0
    signals = 0
    for day in days:
        item = by_day.get(day)
        if item and not item.get("skipped"):
            cap = sum(item["targets"].values())
            signal = timing(method, as_of(series, datetime.fromisoformat(item["at"])))
            if cap == 0 or signal is not None:
                ceiling, target = cap, min(cap, signal or 0.0)
                signals += int(cap > 0)
        ceilings.append(ceiling)
        targets.append(target)
    if not signals:
        raise ValueError("开发期缺少同时具备选股及择时输入的决策，无法校准固定对照")
    goal = fmean(targets)
    low, high = 0.0, max(ceilings)
    for _ in range(40):
        mid = (low + high) / 2
        if fmean(min(c, mid) for c in ceilings) < goal:
            low = mid
        else:
            high = mid
    return dict(
        fixed=round(high, 12),
        meanTarget=goal,
        decisions=signals,
        first=days[0],
        last=days[-1],
        days=len(days),
    )


def split_days(history):
    days = sorted({point["at"][:10] for point in history["curve"] if point["at"][11:16] == "15:00"})
    if len(days) < 6:
        raise ValueError("开发期及独立验证期合计至少需要六个有收盘记录的交易日")
    cut = max(3, min(len(days) - 3, len(days) * 2 // 3))
    return days[:cut], days[cut:]


def replay(lab, spec, history, method, series):
    development, evaluation = split_days(history)
    tape = FrozenSelection(history)
    calibration = calibrate(tape, development, series, method)
    panel = {}
    for digest in history["classicSnapshots"]:
        panel.update(lab.jobs.read_panel(digest, daily_window=False))
    recipe = Recipe.model_validate(spec["rule"]["recipe"])
    capital = spec["capital"]
    runs = {}
    for leg in LEG_NAMES:
        runs[leg] = dict(
            book=new_book(capital),
            runtime=ManagedSelection(tape, method, leg, calibration["fixed"], series),
            daily=[],
            choices=[],
            trades=[],
            peak=capital,
            target=0.0,
            dailyFills=0,
            dailyFees=0.0,
            blocks={},
            executions=[],
        )
    seen = set()
    timeline = history["universeTimeline"]
    for at, bars in frames(panel):
        day, key = str(at.date()), at.isoformat()
        if not evaluation[0] <= day <= evaluation[-1]:
            continue
        entry = classic_universe.as_of(timeline, at)
        if not entry or not any(c in bars for c in entry["codes"]):
            continue
        seen.add(key)
        for run in runs.values():
            book = run["book"]
            point = classic_study.step(
                book, bars, entry, at, at + timedelta(seconds=3), capital, run["runtime"], execution=recipe
            )
            selection = point.get("selection")
            if selection:
                run["choices"].append(selection)
                if not selection.get("skipped"):
                    run["target"] = sum(selection["targets"].values())
            for event in point["events"]:
                if event["action"] != "信号":
                    run["trades"].append(dict(at=key, **event))
                if event["action"] == "成交":
                    run["executions"].append(
                        {k: event[k] for k in ("code", "side", "quantity", "price", "fee")} | {"at": key}
                    )
                if event["action"] == "未成交":
                    run["blocks"][event["reason"]] = run["blocks"].get(event["reason"], 0) + 1
            plan = book.get("rebalancePlan")
            if plan:
                for item in plan["legs"].values():
                    reason = item.get("reason")
                    if item.get("remaining") and reason:
                        run["blocks"].setdefault(reason, 0)
            if at.strftime("%H:%M") == "15:00":
                equity = point["equity"]
                run["peak"] = max(run["peak"], equity)
                selected = (
                    run["choices"][-1] if run["choices"] and run["choices"][-1]["at"][:10] == day else None
                )
                run["daily"].append(
                    dict(
                        at=key,
                        day=day,
                        equity=equity,
                        benchmark=point["benchmark"],
                        target=run["target"],
                        actual=(equity - book["cash"] - book.get("dividendReceivable", 0)) / equity,
                        cash=book["cash"],
                        drawdown=1 - equity / run["peak"],
                        fees=book["fees"],
                        dayFees=round(book["fees"] - run["dailyFees"], 2),
                        fills=book["fills"] - run["dailyFills"],
                        blockers=list(run["blocks"]),
                        executions=run["executions"],
                        targets=selected["targets"] if selected and not selected.get("skipped") else None,
                        marketDay=(as_of(series, at) or {}).get("day"),
                        decision=selected.get("capital") if selected else None,
                        skipped=selected.get("skipped") if selected else None,
                    )
                )
                run.update(dailyFees=book["fees"], dailyFills=book["fills"], blocks={}, executions=[])
    expected = {key for key in tape.decisions if evaluation[0] <= key[:10] <= evaluation[-1]}
    if expected - seen or not expected:
        raise ValueError("验证期缺少可与冻结选股时点配对的历史行情")
    legs, archives = [], {}
    for leg, run in runs.items():
        book, daily = run["book"], run["daily"]
        if [d["day"] for d in daily] != evaluation:
            raise ValueError("三组账户的收盘时间轴无法对齐")
        if not any(
            (d.get("capital") or {}).get("ceiling", 0) > 0 and not d.get("skipped") for d in run["choices"]
        ):
            raise ValueError("验证期没有同时具备择时信号和入选股票的时点")
        curve = [{k: p[k] for k in ("at", "equity", "benchmark")} for p in daily]
        metrics = performance.report(curve, capital, book["fees"], book["executionCosts"])
        legs.append(
            dict(
                leg=leg,
                net=metrics["netReturn"],
                drawdown=metrics["maxDrawdown"],
                fees=book["fees"],
                slippage=book["executionCosts"]["slippage"],
                fills=book["fills"],
                meanActual=fmean(p["actual"] for p in daily),
                meanTarget=fmean(p["target"] for p in daily),
                daily=daily,
            )
        )
        archives[leg] = dict(
            curve=curve,
            decisions=run["choices"],
            trades=run["trades"],
            costs=book["executionCosts"],
            fills=book["fills"],
            fees=book["fees"],
            days=len(daily),
            firstDay=evaluation[0],
            lastDay=evaluation[-1],
            validationStart=evaluation[0],
            validationReturn=metrics["netReturn"],
            validationBenchmark=curve[-1]["benchmark"] / capital - 1,
            engine=ENGINE + "-capital-v1",
            classicSnapshots=history["classicSnapshots"],
            universeTimeline=timeline,
        )
    return dict(
        calibration=calibration, first=evaluation[0], last=evaluation[-1], capital=capital, legs=legs
    ), archives


def accounts(db, study_id):
    return {
        r[0]: r[1]
        for r in db.execute(
            """SELECT json_extract(spec,'$.rule.capitalPolicy.leg'),id
            FROM paper_version WHERE json_extract(spec,'$.rule.capitalPolicy.study')=?""",
            (study_id,),
        )
    }


def read(lab, study_id):
    with lab.db() as db:
        schema(db)
        row = db.execute("SELECT report FROM paper_capital_study WHERE id=?", (study_id,)).fetchone()
        if not row:
            raise HTTPException(404, "资金管理实验不存在")
        return dict(**json.loads(row[0]), id=study_id, accounts=accounts(db, study_id))


def run(lab, version, method):
    with lab.db() as db:
        schema(db)
        spec, history = source(db, version)
    end = date.fromisoformat(history["lastDay"])
    series = market_series(lab.index_store, end)
    relevant = {
        day: row
        for day, row in series.items()
        if day >= str(date.fromisoformat(history["firstDay"]) - timedelta(days=20))
    }
    signature = fingerprint(
        POLICY_VERSION, version, method, history["classicSnapshots"], history["decisions"], relevant
    )
    with lab.db() as db:
        row = db.execute("SELECT id FROM paper_capital_study WHERE signature=?", (signature,)).fetchone()
    if row:
        return read(lab, row[0])
    report, archives = replay(lab, spec, history, method, relevant)
    codes = {code for item in history["universeTimeline"] for code in item["codes"]}
    report["names"] = lab.name_lookup(codes) if lab.name_lookup else {}
    report.update(
        version=version,
        name=spec["rule"]["name"],
        method=method,
        signature=signature,
        market=list(relevant.values()),
        snapshots=history["classicSnapshots"],
    )
    with lab.db() as db:
        db.execute(
            """INSERT INTO paper_capital_study(signature,version,method,created,report,market,archives)
                       VALUES(?,?,?,?,?,?,?) ON CONFLICT(signature) DO NOTHING""",
            (
                signature,
                version,
                method,
                datetime.now(SHANGHAI).isoformat(),
                json.dumps(report),
                json.dumps(relevant),
                json.dumps(archives),
            ),
        )
        study_id = db.execute(
            "SELECT id FROM paper_capital_study WHERE signature=?", (signature,)
        ).fetchone()[0]
    return read(lab, study_id)


def deploy(lab, study_id):
    with lab.db() as db:
        schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM paper_capital_study WHERE id=?", (study_id,)).fetchone()
        if not row:
            raise HTTPException(404, "资金管理实验不存在")
        base = json.loads(
            db.execute("SELECT spec FROM paper_version WHERE id=?", (row["version"],)).fetchone()[0]
        )
        report, archives = json.loads(row["report"]), json.loads(row["archives"])
        existing = accounts(db, study_id)
        for leg in ("DYNAMIC", "MATCHED"):
            if leg in existing:
                continue
            spec = deepcopy(base)
            spec.pop("parent", None)
            rule = spec["rule"]
            rule["capitalPolicy"] = dict(
                version=POLICY_VERSION,
                study=study_id,
                method=row["method"],
                leg=leg,
                fixed=report["calibration"]["fixed"],
            )
            rule["name"] = f"{rule['name'][:70]} · {METHOD_NAMES[row['method']]}{LEG_NAMES[leg]}"
            spec["origin"] = f"资金管理实验 #{study_id} · 原策略 #{row['version']} · 样本外验证后冻结"
            cursor = db.execute(
                "INSERT INTO paper_version(fingerprint,spec,history,created) VALUES(?,?,?,?)",
                (
                    f"capital:{study_id}:{leg}",
                    json.dumps(spec),
                    json.dumps(archives[leg]),
                    datetime.now(SHANGHAI).isoformat(),
                ),
            )
            lab.open_account(db, cursor.lastrowid, lab.spec(db, cursor.lastrowid))
        return accounts(db, study_id)


def verify(lab, policy):
    with lab.db() as db:
        row = db.execute(
            "SELECT version,market FROM paper_capital_study WHERE id=?", (policy.study,)
        ).fetchone()
        spec, history = source(db, row["version"])
    _, archives = replay(lab, spec, history, policy.method, json.loads(row["market"]))
    return archives[policy.leg]
