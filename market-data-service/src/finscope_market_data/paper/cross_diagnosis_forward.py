"""A fixed first window, distinct from the rolling portfolio review."""

import json
import sqlite3
from datetime import date, datetime, time, timedelta
from itertools import pairwise

from ..forecast.trading_calendar import next_session
from . import cross_diagnosis_plan as plan
from . import cross_experiment_archive as archive
from . import cross_forward_review as review
from . import cross_opening_log as journal
from . import cross_position_ledger as ledger
from . import engine, performance_ledger
from .engine import SHANGHAI, money


def load(db, job, family, marker, version, cutoff):
    started, closes = review.load_leg(db, job, family, version, cutoff, plan.WINDOW, from_start=True)
    control = version["control"]
    row = db.execute(
        """
        SELECT v.spec, a.book->'$.diagnosisTrial', t.job, t.control, t.tier, t.family
        FROM paper_version v JOIN paper_account a USING(id)
        JOIN paper_simulation_tier t ON t.version=v.id WHERE v.id=?
    """,
        (version["id"],),
    ).fetchone()
    if not row or row[2:] != (job, control, "EXPLORATORY", family):
        raise ValueError("前向账户与独立实验分组不匹配")
    rule, trace = json.loads(row[0])["rule"], json.loads(row[1] or "{}")
    if (
        trace.get("job") != job
        or trace.get("plan") != marker["plan"]
        or trace.get("control") is not control
        or trace.get("window") != plan.WINDOW
        or rule["crossControl"] is not control
        or rule.get("crossParentControl", False) is not control
        or archive.digest(rule["code"]) != marker["parentCode" if control else "childCode"]
    ):
        raise ValueError("实验版本、原主策略源码或判断记录的绑定不符")
    return started, closes, trace["days"], rule


def validate_days(days, started, through):
    stamp = datetime.fromisoformat(started).astimezone(SHANGHAI)
    first = next_session(stamp.date() - timedelta(days=int(stamp.time() < time(15))))
    if not first or str(first) <= through:
        raise ValueError("首次估值日缺少已核日历或与回测重叠")
    if days and days[0] != str(first):
        raise ValueError("缺少开户后首个收盘日，不能后移起点")
    for before, after in pairwise(days):
        if next_session(date.fromisoformat(before)) != date.fromisoformat(after):
            raise ValueError("缺少连续结算日或交易日历，不能跳过缺口")
    return str(first)


def reconcile(closes, events, capital):
    cash, holdings = capital, {}
    for point, orders in zip(closes, [[], *events], strict=True):
        if not review.valid_close(point) or min(point["cash"], point["receivable"]) < 0:
            raise ValueError("收盘估值或公司权益未核平")
        updated, flow = ledger.roll(holdings, orders)
        cash = ledger.funds_after(cash, holdings, flow, point.get("earnedCash", {}))
        if updated != point["holdings"] or cash != money(point["cash"] + point["receivable"]):
            raise ValueError("持仓、成交、税费和收盘资金未核平")
        holdings = updated


def verify_fill(event, bar, end):
    """Reprice one target order from the recorded first bar without running or changing a book."""
    side, quantity = event["side"], event["quantity"]
    lot = engine.trading_lot(event["code"])
    price = round(bar.open * (1 + engine.SLIPPAGE if side == "BUY" else 1 - engine.SLIPPAGE), 4)
    price = min(bar.high, max(bar.low, price))
    gross = money(quantity * price)
    tax = gross * engine.SELL_TAX if side == "SELL" else 0.0
    if (
        event.get("available") != end.replace(minute=30).isoformat()
        or event.get("planAt") != event["available"]
        or engine.unfilled_reason(event, bar, end)
        or event.get("executionOpen") != bar.open
        or event["price"] != price
        or type(quantity) is not int
        or quantity <= 0
        or quantity % lot
        or quantity > int(bar.volume * 0.05)
        or quantity > event["quantityRequested"]
        or event["fee"] != money(max(engine.MIN_COMMISSION, gross * engine.COMMISSION_RATE) + tax)
        or event.get("stampTax") != money(tax)
    ):
        raise ValueError(f"{end.date()} {event['code']} 开盘成交、整手或税费与首根五分钟行情不符")


def opening(db, account, trace, signal, day, events):
    entry = trace.get(signal)
    if not entry or entry["target"] != day or not (signal + "T15:00:00" <= entry["frozen"] < day + "T09:30:00"):
        raise ValueError(f"{signal} 缺少开盘前已冻结的决策")
    codes = entry["codes"]
    if codes != sorted(set(codes)) or len(codes) != entry["orders"]:
        raise ValueError(f"{signal} 冻结的开盘取价名单与数量不符")
    if not codes:
        if events:
            raise ValueError(f"{day} 空仓且没有目标的账户出现未计划委托")
        return entry
    row = db.execute(
        """
        SELECT frozen, phase, missing, finished, codes FROM paper_cross_opening WHERE account=? AND day=?
    """,
        (account, day),
    ).fetchone()
    end = datetime.combine(date.fromisoformat(day), time(9, 35), SHANGHAI)
    if (
        not row
        or row[0] != entry["frozen"]
        or row[1] != journal.Phase.MATCHED
        or row[2] is None
        or json.loads(row[2]) != []
        or not row[3]
        or not end <= datetime.fromisoformat(row[3]) < end + timedelta(minutes=5)
        or json.loads(row[4]) != codes
    ):
        raise ValueError(f"{day} 开盘回执、取价名单或撮合时点不完整")
    quotes = journal.restore(db, set(codes), end, datetime.fromisoformat(row[3]))
    if quotes.keys() != set(codes):
        raise ValueError(f"{day} 缺少撮合前已记录的首根五分钟行情")
    if events:
        row = db.execute(
            "SELECT point FROM paper_point WHERE id=? AND at=?", (account, end.isoformat())
        ).fetchone()
        point = json.loads(row[0]) if row else {}
        if point.get("at") != end.isoformat() or point.get("events") != events:
            raise ValueError(f"{day} 存在首根五分钟以外的委托或成交")
        traded = set()
        for event in events:
            code = event["code"]
            if code not in quotes or code in traded:
                raise ValueError(f"{day} 委托证券不在计划内或重复委托")
            traded.add(code)
            if event["action"] == "成交":
                verify_fill(event, quotes[code][0], end)
    return entry


def audit(db, versions, traces, days, events):
    counts = {"checked": 0, "hits": 0, "missing": 0, "hitDays": 0, "targetDays": 0}
    for i, (signal, day) in enumerate(pairwise(days)):
        main, peer = [
            opening(db, version["id"], trace, signal, day, orders[i])
            for version, trace, orders in zip(versions, traces, events, strict=True)
        ]
        if not main.get("frame") or main["frame"] != peer["frame"]:
            raise ValueError(f"{signal} 父子版本候选输入不一致")
        checks = main.get("checks")
        if (
            not checks
            or any(type(checks.get(k)) is not int or checks[k] < 0 for k in ("checked", "hits", "missing"))
            or checks["hits"] > checks["checked"]
        ):
            raise ValueError(f"{signal} 缺少可核验的新增规则判断")
        for name in ("checked", "hits", "missing"):
            counts[name] += checks[name]
        counts["hitDays"] += int(checks["hits"] > 0)
        changed = main["weights"] != peer["weights"]
        counts["targetDays"] += int(changed)
        different = review.trades(events[0][i]) != review.trades(events[1][i])
        if changed and not counts["hits"] or different and not counts["targetDays"]:
            raise ValueError(f"{day} 规则触发前已出现目标或成交差异")
    return counts


def verdict(total, counts):
    if not counts["checked"] or not counts["hits"]:
        return {"reason": "规则没有有效触发，无法评价"}
    if not total["fillDays"] or not all(total[side]["fills"] for side in ("strategy", "control")):
        return {"reason": "需两边均有成交，且实际成交发生变化"}
    gap = money(total["strategy"]["pnl"] - total["control"]["pnl"])
    return {"metric": "NET", "netGap": gap, "met": gap > 0}


def evaluate(db, store, job, study, marker, cutoff):
    versions = sorted(study["versions"], key=lambda v: v["control"])
    if (
        marker["protocol"] != plan.PROTOCOL
        or marker["window"] != plan.WINDOW
        or marker["parent"] != study["revisionOf"]["job"]
        or [v["control"] for v in versions] != [False, True]
        or versions[0]["id"] == versions[1]["id"]
        or any(v["capital"] != study["funding"]["amount"] for v in versions)
    ):
        raise ValueError("需要同本金的一对独立实验账户")
    left, right = [load(db, job, study["family"], marker, v, cutoff) for v in versions]
    started = left[0]
    if started != right[0] or not marker["frozenAt"] <= started <= cutoff.isoformat():
        raise ValueError("开户时间不一致或早于冻结时点")
    for field in (
        "image",
        "crossUniverse",
        "crossUniverseMode",
        "crossCadence",
        "crossSignalSet",
        "crossTargetExecution",
    ):
        if left[3].get(field) != right[3].get(field):
            raise ValueError("父子两版的运行条款不同")
    dates = [[point["at"][:10] for point in account[1]] for account in (left, right)]
    if dates[0] != dates[1]:
        raise ValueError("双方收盘日期不一致，等待共同结算")
    days = dates[0]
    base = validate_days(days, started, study["holdout"]["end"])
    result = {"started": started, "base": base, "days": max(0, len(days) - 1), "window": plan.WINDOW}
    if not days:
        return result
    legs, events = [], []
    for version, (_, closes, _, _) in zip(versions, (left, right), strict=True):
        opening_fills = review.executions(db, version["id"], started, closes[:1], {})
        if any(opening_fills):
            raise ValueError("首次估值前已有委托或成交，无法作为共同起点")
        orders = review.executions(db, version["id"], closes[0]["at"], closes[1:], {}) if len(days) > 1 else []
        reconcile(closes, orders, version["capital"])
        legs.append(closes[1:])
        events.append(orders)
    result["end"] = days[-1]
    if len(days) == 1:
        return result
    counts = audit(db, versions, [left[2], right[2]], days, events)
    levels = performance_ledger.benchmark_levels(store, days, 100000.0)
    if not all(levels.get(d) for d in days):
        raise ValueError("沪深 300 缺少同区间收盘价")
    total = review.segment(
        legs, events, [v["capital"] for v in versions], [levels[d] for d in days], 0, len(days) - 1
    )
    if any(total[k]["expired"] for k in ("strategy", "control")):
        raise ValueError("开盘窗口已过，不能将执行失败归入策略效果")
    result.update(checks=counts, total=total)
    if result["days"] == plan.WINDOW:
        result["test"] = verdict(total, counts)
    return result


def observe(db, store, job, study, marker, cutoff):
    try:
        return evaluate(db, store, job, study, marker, cutoff)
    except (
        OSError,
        sqlite3.Error,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
        json.JSONDecodeError,
    ):
        return {"reason": "前向决策或结算档案缺失，暂不评价"}
    except ValueError as error:
        return {"reason": str(error)}


def feedback(db, store, cutoff):
    """Return only mature, reconciled evidence from dates strictly before the author's cutoff day."""
    rows = db.execute(
        """
        SELECT j.id,j.request->'$.diagnosisTrial',w.result
        FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state='DONE' AND j.created<? AND j.auto_key GLOB ?
        AND json_type(j.request,'$.personalStudy') IS NULL
        ORDER BY j.id DESC LIMIT 12
    """,
        (cutoff.isoformat(), plan.PROTOCOL + ":*"),
    )
    result = []
    for job, data, raw in rows:
        try:
            marker = json.loads(data)
            (study,) = json.loads(raw)["studies"].values()
            report = evaluate(db, store, job, study, marker, cutoff)
            if "met" not in report.get("test", {}) or report["end"] >= cutoff.date().isoformat():
                continue
            stage = study["revisionTest"]["basis"]["diagnosis"]["stage"]
            total = report["total"]
            result.append(
                {
                    "job": job,
                    "parent": marker["parent"],
                    "change": plan.LABEL[stage],
                    "base": report["base"],
                    "end": report["end"],
                    "days": report["days"],
                    "hitDays": report["checks"]["hitDays"],
                    "fillDays": total["fillDays"],
                    "childNet": total["strategy"]["pnl"],
                    "parentNet": total["control"]["pnl"],
                    "feesGap": money(total["strategy"]["fees"] - total["control"]["fees"]),
                    "drawdownGap": total["drawdownGap"],
                    **report["test"],
                }
            )
        except (
            ValueError,
            KeyError,
            AttributeError,
            IndexError,
            TypeError,
            ArithmeticError,
            sqlite3.Error,
            OSError,
        ):
            continue
    return result
