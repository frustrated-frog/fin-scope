"""Reconcile a funded strategy against its own control, by security and settlement day."""
from collections import defaultdict
from datetime import date
import json

from ..forecast.trading_calendar import consecutive_observed_sessions
from . import forward_attribution
from .engine import money


def _daily(points, capital):
    prior = None
    pending = []
    days = {}
    for point in points:
        pending.append(point)
        if point["at"][11:16] != "15:00":
            continue
        if point.get("stale") or set(point.get("holdings", {})) != set(point.get("positionValues", {})):
            return None
        net = money(point["equity"] - (prior["equity"] if prior else capital))
        fees = sum(e["fee"] for p in pending for e in p["events"] if e["action"] == "成交")
        report = forward_attribution.summarize(pending, prior, capital, net, money(fees))
        if report["stocks"] is None:
            return None
        days[point["at"][:10]] = report
        prior = point
        pending = []
    return days


def trade_review(points, capital):
    """One episode per security from opening to flat. Never treat open P&L as a win."""
    daily = _daily(points, capital)
    if not daily or len(daily) != len(points):
        return {"reason": "需要完整的逐日收盘持仓和成交"}
    active, closed = {}, []
    for point in points:
        day = point["at"][:10]
        if point.get("unresolvedActions"):
            return {"reason": "存在未处理权益，暂不归入交易盈亏"}
        for stock in daily[day]["stocks"]:
            code = stock["code"]
            trade = active.setdefault(code, dict(code=code, start=day, days=0, net=0., fees=0.,
                                                firstClose=stock["net"], peak=0.))
            trade["days"] += 1
            trade["net"] = money(trade["net"] + stock["net"])
            trade["fees"] = money(trade["fees"] + stock["fees"])
            trade["peak"] = max(trade["peak"], trade["net"])
            if code not in point["holdings"]:
                trade.update(end=day, giveback=money(trade["peak"] - trade["net"]))
                closed.append(active.pop(code))
    realized = money(sum(t["net"] for t in closed))
    opened = money(sum(t["net"] for t in active.values()))
    return dict(closed=len(closed), wins=sum(t["net"] > 0 for t in closed), closedNet=realized,
                openPositions=len(active), openNet=opened,
                unallocated=money(points[-1]["equity"] - capital - realized - opened),
                lossFromEntry=sum(t["net"] < 0 and t["peak"] == 0 for t in closed),
                turnedLoss=sum(t["net"] < 0 and t["peak"] > 0 for t in closed),
                feeLoss=sum(t["net"] < 0 <= t["net"] + t["fees"] for t in closed),
                worst=sorted((t for t in closed if t["net"] < 0), key=lambda t: t["net"])[:3])


def _exposure_effect(points, shared, levels):
    """Benchmark equivalent of prior-close invested value differences, not an extra profit component."""
    if not levels:
        return None
    positions = [{p["at"][:10]: sum(p["positionValues"].values()) for p in series} for series in points]
    result = 0.
    for prior, day in zip(shared, shared[1:]):
        if not levels.get(day) or not levels.get(prior):
            return None
        result += (positions[0][prior] - positions[1][prior]) * (levels[day] / levels[prior] - 1)
    return money(result)


def compare(points, capital, levels=None):
    a, b = (_daily(series, capital) for series in points)
    if a is None or b is None:
        return dict(reason="收盘估值、持仓市值或成交明细不完整")
    shared = sorted(a.keys() & b.keys())
    if not shared:
        return dict(reason="等待两个账户共同收盘")
    end = shared[-1]
    dates = list(map(date.fromisoformat, shared))
    if any(day <= end for day in a.keys() ^ b.keys()) or not all(
        consecutive_observed_sessions(x, y) for x, y in zip(dates, dates[1:])
    ):
        return dict(reason="收盘日期不一致或不连续，无法逐日拆分")
    stocks = defaultdict(lambda: dict(onlyStrategy=0., onlyControl=0., shared=0., days=0))
    fees = rights = 0.
    for day in shared:
        main, control = a[day], b[day]
        fees += control["fees"] - main["fees"]
        rights += main["receivableChange"] - control["receivableChange"]
        left, right = ({r["code"]: r["net"] for r in side["stocks"]} for side in (main, control))
        for code in left.keys() | right.keys():
            key = "shared" if code in left and code in right else "onlyStrategy" if code in left else "onlyControl"
            stocks[code][key] += left.get(code, 0.) - right.get(code, 0.)
            stocks[code]["days"] += 1
    rows = []
    keys = ("onlyStrategy", "onlyControl", "shared")
    for code, values in stocks.items():
        parts = {key: money(values[key]) for key in keys}
        rows.append(dict(code=code, days=values["days"], net=money(sum(parts.values())), **parts))
    rows.sort(key=lambda r: (-abs(r["net"]), r["code"]))
    totals = {key: money(sum(r[key] for r in rows)) for key in keys}
    net = money(a[end]["closing"] - b[end]["closing"])
    return dict(start=shared[0], end=end, days=len(shared), capital=capital, net=net, feeEffect=money(fees),
                receivable=money(rights), residual=money(net - sum(totals.values()) - rights),
                exposureEffect=_exposure_effect(points, shared, levels), stocks=rows, **totals)


class Recorder:
    def __init__(self):
        self.points = [[], []]

    def record(self, arm, day, book, closing, trades):
        point = dict(closing, events=trades)
        forward_attribution.record_marks(book, point)
        self.points[arm].append(point)


def forward(db, versions, cutoff="9999"):
    legs = {v["control"]: v for v in versions}
    if len(versions) != 2 or legs.keys() != {False, True} or legs[False]["capital"] != legs[True]["capital"]:
        return dict(reason="需要同本金的主策略和对照账户")
    points = [[json.loads(raw) for raw, in db.execute(
        "SELECT point FROM paper_point WHERE id=? AND at<=? ORDER BY at", (legs[control]["id"], cutoff)
    )] for control in (False, True)]
    return compare(points, legs[False]["capital"])


def compact(result, names, limit=10):
    rows = result.get("stocks", [])
    return dict(result, stocks=[dict(r, name=names.get(r["code"])) for r in rows[:limit]],
                remaining=len(rows[limit:]), other=money(sum(r["net"] for r in rows[limit:])))
