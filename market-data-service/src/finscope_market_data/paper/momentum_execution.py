"""Read-only attribution of the frozen momentum selection experiment, from ranks to actual fills."""

import zlib
from collections import Counter, defaultdict
from datetime import datetime, time
from enum import StrEnum
from math import isclose
from statistics import fmean

from . import minute_continuity
from . import momentum_experiment as experiment
from . import momentum_selection as selection
from . import momentum_trial as trial
from .cross_execution import ArchivedTape
from .engine import (
    ENGINE,
    INTERVAL,
    RANKED_CASH_ENGINE,
    RANKED_ENGINE,
    Rule,
    has_matching_window,
    money,
    one_lot_cost,
    trading_lot,
)


class Gate(StrEnum):
    HELD = "已有持仓"
    PENDING = "同股买单在途"
    FULL = "持仓已满"
    RESERVED = "在途买单占满余席"
    PRIORITY = "前排委托占满余席"
    WINDOW = "无有效撮合窗口"
    LOT = "单席预算不足一手"
    CASH = "现金不足一手"
    COMMITTED = "预留后现金不足"
    READY = "预计可买"


def _gate(code, held, pending, slots, issued, window, minimum, cap, cash, available):
    if code in held:
        return Gate.HELD
    if code in pending:
        return Gate.PENDING
    free = slots - len(held)
    if free <= 0:
        return Gate.FULL
    if free <= len(pending):
        return Gate.RESERVED
    if free <= len(pending) + issued:
        return Gate.PRIORITY
    if not window:
        return Gate.WINDOW
    if cap < minimum:
        return Gate.LOT
    if cash < minimum:
        return Gate.CASH
    if available < minimum:
        return Gate.COMMITTED
    return Gate.READY


def _settle(frame, pending):
    """Resolve the exact earlier order, including delayed, expired and cross-session rejections."""
    for event in frame.point["events"]:
        if event["side"] != "BUY" or event["action"] == "信号":
            continue
        row = pending.pop(event["code"], None)
        if not row or row["available"] != event["available"] or event["action"] not in ("成交", "未成交"):
            raise ValueError("动量买单与前序候选无法一一对应")
        row["resolved"] = frame.point["at"]
        if event["action"] == "成交":
            row.update(quantity=event["quantity"], price=event["price"], fee=event["fee"])
        else:
            row["rejected"] = event["reason"]


def _decision(frame, pending, slots):
    point = frame.point
    engine = point.get("rankedEngine", ENGINE)
    checked = engine in (RANKED_CASH_ENGINE, RANKED_ENGINE)
    held = point["holdings"]
    cap = money(point["equity"] / slots)
    cash = point["cash"]
    window = frame.at.date() == frame.ready.date() and has_matching_window(frame.ready)
    remaining = money(cash - sum(row["budget"] for row in pending.values()))
    orders = {e["code"]: e for e in point["events"] if e["side"] == "BUY" and e["action"] == "信号"}
    fresh = {}
    members = []
    for rank, code in enumerate(frame.picks[selection.BASE], 1):
        minimum = money(one_lot_cost(code, frame.closes[code]))
        available = max(0, min(cap, remaining))
        gate = _gate(code, held, pending, slots, len(fresh), window, minimum, cap, cash, available)
        order = orders.get(code)
        # Historical v2 issued orders without checking cash or time. Keep its actual orders and
        # apply the signal-time lot estimate separately, without using any subsequent prices.
        expected = gate == Gate.READY or (
            engine == ENGINE and gate in (Gate.WINDOW, Gate.LOT, Gate.CASH, Gate.COMMITTED)
        )
        if engine == RANKED_CASH_ENGINE and gate == Gate.WINDOW:
            expected = available >= minimum
        if bool(order) != expected:
            raise ValueError("动量候选的席位或预算与原委托不一致")
        row = {
            "code": code,
            "score": frame.scores[code],
            "rank": rank,
            "lot": trading_lot(code),
            "minimum": minimum,
            "availableCash": available,
            "gate": gate,
            "overCap": minimum > cap,
            "free": max(0, slots - len(held) - len(pending) - len(fresh)),
        }
        if order:
            budget = available if checked else cap
            if order["budget"] != budget or order["rank"] != rank or order["available"] != frame.ready.isoformat():
                raise ValueError("动量委托时间、名次或预算与决策不一致")
            row.update(available=order["available"], budget=budget)
            fresh[code] = row
            remaining = money(remaining - budget)
        members.append(row)
    if orders.keys() != fresh.keys():
        raise ValueError("发现候选之外的买入委托")
    decision = {
        "at": point["at"],
        "engine": engine,
        "cash": cash,
        "cap": cap,
        "held": len(held),
        "pending": len(pending),
        "members": members,
    }
    pending.update(fresh)
    return decision


def ledger(frames, slots):
    pending = {}
    decisions = {}
    for frame in frames:
        _settle(frame, pending)
        decision = _decision(frame, pending, slots)
        if decision["members"]:
            decisions[decision["at"]] = decision
    return decisions


def counts(rows):
    gates = Counter(r["gate"] for r in rows)
    rejected = Counter(r["rejected"] for r in rows if "rejected" in r)
    return {
        "candidates": len(rows),
        "buyable": gates[Gate.READY],
        "submitted": sum("budget" in r for r in rows),
        "filled": sum("quantity" in r for r in rows),
        "outside": sum("quantity" in r and r["gate"] != Gate.READY for r in rows),
        "overCap": dict(Counter(r["gate"] for r in rows if r["overCap"])),
        "buyableRejections": dict(
            Counter(r["rejected"] for r in rows if "rejected" in r and r["gate"] == Gate.READY)
        ),
        "pending": sum("budget" in r and "quantity" not in r and "rejected" not in r for r in rows),
        "gates": dict(gates),
        "rejections": dict(rejected),
    }


def _matched(match, decisions):
    decision = decisions[match["at"]]
    members = decision["members"]
    returns = {}
    for row, quote in zip(members, match["members"], strict=True):
        if row["code"] != quote["code"] or row.get("quantity", 0) != quote["quantity"]:
            raise ValueError("成交归因与原选股样本不符")
        returns[row["code"]] = quote["close"] / quote["open"] - 1 - match["pool"]
    eligible = [returns[r["code"]] for r in members if r["gate"] == Gate.READY]
    fills = [returns[r["code"]] for r in members if "quantity" in r]
    if not fills:
        raise ValueError("同批买入样本缺少成交")
    if not eligible:
        return None
    high, ready, filled = fmean(returns.values()), fmean(eligible), fmean(fills)
    # At a single signal, sum((ready - excluded return) / high count) = ready - high.
    # This describes selection at fixed prices. It does not simulate freeing a slot.
    contributions = Counter()
    for row in members:
        if row["gate"] != Gate.READY:
            contributions[row["gate"]] += (ready - returns[row["code"]]) / len(members)
    return high, ready, filled, contributions


def decompose(matches, decisions):
    daily = defaultdict(list)
    included, omitted = [], []
    for match in matches:
        values = _matched(match, decisions)
        stamp = match["at"]
        if values is None:
            omitted.append(stamp)
        else:
            daily[stamp[:10]].append(values)
            included.append(stamp)
    rows = [r for stamp in included for r in decisions[stamp]["members"]]
    result = {"times": included, "omitted": omitted, "days": len(daily), "counts": counts(rows)}
    if not daily:
        return result

    def weighted(metric):
        return fmean(fmean(metric(row) for row in group) for group in daily.values())

    high, ready, filled = (weighted(lambda values, i=i: values[i]) for i in range(3))
    parts = {gate: weighted(lambda v, g=gate: v[3][g]) for gate in result["counts"]["gates"] if gate != Gate.READY}
    if not isclose(sum(parts.values()), ready - high, abs_tol=1e-12):
        raise ValueError("可买筛选差额没有核平")
    return {**result, "high": high, "ready": ready, "filled": filled, "parts": parts}


def study(spec, rows, previous, first, *, frozen=None):
    rule = Rule.model_validate(spec["rule"])
    frames, _ = selection.replay_entries(spec, rows, previous, rule, audit=frozen is not None)
    if not frames or frames[-1].at.time() != time(15) or frames[0].at.date().isoformat() < first:
        raise ValueError("缺少成交归因所需的完整区间")
    end = frames[-1].at.date().isoformat()
    decisions = ledger(frames, rule.slots)
    _, samples = selection.diagnose(frames, trial.sessions(first, end))
    if frozen is not None and samples != frozen["horizons"]:
        raise ValueError("选股价格样本与登记档案不一致")
    totals = counts([r for d in decisions.values() for r in d["members"]])
    return {
        "first": first,
        "end": end,
        "slots": rule.slots,
        "totals": totals,
        "decisions": decisions,
        "horizons": {key: decompose(h["matches"], decisions) for key, h in samples.items()},
    }


def _attach_windows(decisions, batches):
    for decision in decisions.values():
        for row in decision["members"]:
            if not row.get("rejected"):
                continue
            available = datetime.fromisoformat(row["available"])
            if datetime.fromisoformat(row["resolved"]) - available > 2 * INTERVAL:
                row["windows"] = minute_continuity.expired_windows(batches, row["available"])


def report(database, version, day, now, *, forward):
    """Rebuild from the same frozen registration. No writes, new account or independent clock."""
    with ArchivedTape.read(database) as db:
        db.execute("BEGIN")
        spec, saved = experiment.registration(db, database, version, day, now, selection=True)
        if "reason" in saved:
            return saved
        result = saved["result"]
        if forward:
            cutoff = experiment.last_close(now)
            due, rows = experiment.observation_rows(db, version, result, min(day or cutoff, cutoff))
            if not due:
                return {"reason": "等待登记后的首个收盘"}
            if not rows:
                return {"reason": f"缺少 {due[-1]} 收盘，不能用其他日期替代"}
            previous = result["lastAt"]
            first = due[0]
        else:
            previous = saved["identity"]["started"]
            first = result["history"][0]["first"]
            rows = experiment.historical_rows(db, version, saved)
        batches = minute_continuity.read(db, first, rows[-1][0][:10]) if rows else {}
    if not forward and experiment.input_digest(rows) != result["inputDigest"]:
        raise ValueError("成交归因的原始输入已变更，保留登记结果")
    try:
        period = study(spec, rows, previous, first, frozen=None if forward else result["history"][0])
    except (TypeError, IndexError, KeyError, zlib.error) as exc:
        raise ValueError("成交归因的决策快照或账本不完整") from exc
    _attach_windows(period["decisions"], batches)
    return {**period, "fingerprint": saved["digest"]}
