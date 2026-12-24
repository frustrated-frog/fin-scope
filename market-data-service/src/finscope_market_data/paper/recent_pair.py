"""Three-session diagnostics on recorded paired ledgers, independent of admission and research ranking."""

import json
from datetime import date

from ..forecast.trading_calendar import previous_session
from ..overnight.engine import expected_times
from . import forward_attribution, performance_ledger
from .cross_enrollment import finite
from .engine import money

SESSIONS = 3


def _leg(before, after, fills):
    fees = money(sum(fill["fee"] for fill in fills))
    pnl = money(after["equity"] - before["equity"])
    sold = set()
    repurchases = set()
    for fill in fills:
        key = fill["at"][:10], fill["code"]
        if fill["side"] == "SELL":
            sold.add(key)
        elif key in sold:
            repurchases.add(key)
    return {
        "opening": before["equity"],
        "net": pnl / before["equity"],
        "pnl": pnl,
        "beforeFees": money(pnl + fees),
        "fees": fees,
        "fills": len(fills),
        "repurchases": len(repurchases),
    }


def _signature(fills):
    return sorted((f["at"], f["code"], f["side"], f["quantity"], f["price"], f["fee"]) for f in fills)


def compare(before, after, fills, benchmark):
    main, control = [_leg(*items) for items in zip(before, after, fills, strict=True)]
    reason = None
    if not main["fills"] or not control["fills"]:
        reason = "至少一侧没有成交，仅展示账面差额"
    elif _signature(fills[0]) == _signature(fills[1]):
        reason = "两侧成交相同，账面差额可能来自期初持仓"
    return {
        "start": before[0]["at"][:10],
        "end": after[0]["at"][:10],
        "strategy": main,
        "control": control,
        "benchmark": benchmark,
        "grossGap": money(main["beforeFees"] - control["beforeFees"]),
        "feeSaving": money(control["fees"] - main["fees"]),
        "pnlGap": money(main["pnl"] - control["pnl"]),
        "reason": reason,
    }


def daily(legs, events, levels):
    """Use the already reconciled window, including the close immediately before the three days."""
    if len(legs[0]) <= SESSIONS:
        return None
    before = [leg[-SESSIONS - 1] for leg in legs]
    after = [leg[-1] for leg in legs]
    fills = [
        [event for orders in days[-SESSIONS:] for event in orders if event["action"] == "成交"] for days in events
    ]
    prices = levels[-SESSIONS - 1 :]
    result = compare(before, after, fills, prices[-1] / prices[0] - 1 if all(prices) else None)
    contributions = []
    for start, end, trades, arm in zip(before, after, fills, ("strategy", "control"), strict=True):
        report = forward_attribution.summarize(
            [{**end, "events": trades}], start, start["equity"], result[arm]["pnl"], result[arm]["fees"]
        )
        if report["residual"] != 0 or report["receivableChange"] != 0:
            result["attributionIssue"] = "存在应收变化或未分摊损益，暂不计算单股差额"
            return result
        contributions.append({item["code"]: item["net"] for item in report["stocks"]})
    left, right = contributions
    gaps = [
        {
            "code": code,
            "strategy": left.get(code, 0),
            "control": right.get(code, 0),
            "gap": money(left.get(code, 0) - right.get(code, 0)),
        }
        for code in sorted(left.keys() | right.keys())
    ]
    result["stocks"] = sorted((row for row in gaps if row["gap"]), key=lambda row: -abs(row["gap"]))[:3]
    return result


def momentum(db, version, end, store):
    """The embedded control shares decision times but has no historic per-stock closing marks."""
    days = [end[:10]]
    for _ in range(SESSIONS):
        prior = previous_session(date.fromisoformat(days[0]))
        if prior is None:
            return {"unavailable": "交易日历不足"}
        days.insert(0, str(prior))
    rows = db.execute(
        """SELECT at,point FROM paper_point WHERE id=? AND at>=? AND at<=? ORDER BY at""",
        (version, days[0] + "T15:00", end),
    )
    points = []
    for at, raw in rows:
        point = json.loads(raw)
        if point.get("at") != at or at[:10] not in days:
            return {"unavailable": "估值记录的时间与交易日期不一致"}
        points.append(point)
    if not points or points[0]["at"][:16] != days[0] + "T15:00":
        return {"unavailable": f"缺少 {days[0]} 期初收盘"}
    for point in (points[0], points[-1]):
        if (
            point.get("stale")
            or point.get("unverifiedActions")
            or not all(finite(point.get(key)) and point[key] > 0 for key in ("equity", "control"))
        ):
            return {"unavailable": "区间端点的估值或权益待核验"}
    fills = []
    for field in ("events", "controlEvents"):
        trades = []
        for point in points[1:]:
            if not isinstance(point.get(field), list):
                return {"unavailable": "缺少同步成交记录"}
            for event in point[field]:
                if not isinstance(event, dict) or not event.get("action"):
                    return {"unavailable": "缺少同步成交记录"}
                if event["action"] != "成交":
                    continue
                if (
                    not forward_attribution.has_execution_terms(event)
                    or not finite(event.get("fee"))
                    or event["fee"] < 0
                ):
                    return {"unavailable": "成交或税费数据不完整"}
                trades.append({**event, "at": point["at"]})
        fills.append(trades)
    prices = performance_ledger.benchmark_levels(store, days, 100000.0)
    benchmark = prices[days[-1]] / prices[days[0]] - 1 if len(prices) == len(days) else None

    def pair(point):
        return [point, {"at": point["at"], "equity": point["control"]}]

    result = compare(pair(points[0]), pair(points[-1]), fills, benchmark)
    # The per-point missedBars counter cannot see the afternoon after the last recorded point.
    clocks = expected_times("15:00")
    recorded = {p["at"][:16] for p in points[1:]}
    expected = {day + "T" + clock for day in days[1:] for clock in clocks}
    result["coverage"] = {
        "observed": len(expected & recorded),
        "expected": len(expected),
        "missingCloses": [day for day in days[1:] if day + "T15:00" not in recorded],
        "stale": sum(bool(p.get("stale") or p.get("unverifiedActions")) for p in points[1:]),
    }
    return result
