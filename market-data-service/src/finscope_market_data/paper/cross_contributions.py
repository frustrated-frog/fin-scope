"""Reconcile a funded strategy against its own control, by security and settlement day."""
from collections import defaultdict
from datetime import date
import json

from ..forecast.trading_calendar import consecutive_observed_sessions
from . import cross_trade_path, forward_attribution, research_rights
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


def trade_review(points, capital, *, panel=None, skipped=None, detail=False):
    """Group fills only through the latest completed close. Never turn an open P&L into a win."""
    closes, events = [], []
    for point in points:
        events.extend(point["events"])
        if point["at"][11:16] == "15:00":
            closes.append(dict(point, events=events))
            events = []
    daily = _daily(closes, capital)
    if not daily or len(daily) != len(closes):
        return {"reason": "需要完整的逐日收盘持仓和成交"}
    if any(p.get("unresolvedActions") for p in closes):
        return {"reason": "存在未处理权益，暂不归入交易盈亏"}
    dates = list(map(date.fromisoformat, daily))
    if not all(consecutive_observed_sessions(x, y) for x, y in zip(dates, dates[1:])):
        return {"reason": "收盘日期不连续，暂不归入交易盈亏"}
    trades = cross_trade_path.episodes(closes, daily)
    report = cross_trade_path.summarize(trades, closes[-1]["equity"] - capital)
    if detail:
        report["trades"] = trades
        if panel is not None:
            report["switches"] = cross_trade_path.observations(trades, list(daily), panel, skipped or {})
    return report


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
        cash = defaultdict(float)
        for claim in book.get("entitlements", {}).values():
            if claim["day"] == day:
                for event in claim.get("events", []):
                    if event.get("recognized"):
                        cash[claim["code"]] += research_rights.cash_amount(claim, event)
        point = dict(closing, events=trades, earnedCash=dict(cash))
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
