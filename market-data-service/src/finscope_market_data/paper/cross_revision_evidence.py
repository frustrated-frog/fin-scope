"""Bounded, settled evidence for a single five-minute parent. No holdout observations here."""
from datetime import date
import json
from math import isfinite

from ..forecast.trading_calendar import previous_session
from . import cross_contributions, cross_enrollment
from .engine import money

ORDER_FIELDS = ("at", "code", "side", "action", "quantity", "quantityRequested", "price", "fee", "fillStatus", "reason")
REVIEW_FIELDS = ("closed", "wins", "closedNet", "openPositions", "openNet", "lossFromEntry", "turnedLoss",
                 "feeLoss", "giveback", "unallocated")
TRADE_FIELDS = ("code", "start", "end", "net", "fees", "peak", "trough", "giveback")


def brief(row, fields):
    return {k: row[k] for k in fields if k in row}


def summarize(metrics, review, orders):
    trades = review["trades"]
    rejected = [e for e in orders if e.get("action") == "未成交"]
    losses = sorted((t for t in trades if t.get("end") and t["net"] < 0), key=lambda t: t["net"])
    return dict(brief(metrics, ("net", "maximumDrawdown", "fees", "fills")), **brief(review, REVIEW_FIELDS),
                unfilled=len(rejected), recentOrders=[brief(e, ORDER_FIELDS) for e in orders[-6:]],
                recentRejected=[brief(e, ORDER_FIELDS) for e in rejected[-3:]],
                losses=[brief(t, TRADE_FIELDS) for t in losses[:3]])


def evidence(start, end, days, main, control):
    # Exclude every name held by the main account at any point. No hypothetical fill or added P&L.
    owned = {t["code"] for t in main[1]["trades"]}
    exclusive = [t for t in control[1]["trades"] if t.get("end") and t["code"] not in owned]
    examples = sorted(exclusive, key=lambda t: -abs(t["net"]))[:4]
    return dict(start=start, end=end, days=days, strategy=summarize(*main), control=summarize(*control),
                onlyControl=dict(count=len(exclusive), net=money(sum(t["net"] for t in exclusive)),
                                 examples=[brief(t, TRADE_FIELDS) for t in examples]))


def development(sample):
    if cross_enrollment.incomplete_tape(sample):
        return None
    legs = []
    for side, review, orders in (("strategy", "tradeReview", "orders"), ("control", "controlReview", "controlOrders")):
        report = sample.get(review, {})
        if report.get("reason") or "trades" not in report or abs(report.get("unallocated", 1)) > .01:
            return None
        legs.append((sample[side], report, sample[orders]))
    return evidence(sample["start"], sample["end"], sample["days"], *legs)


def settled_leg(points, capital):
    review = cross_contributions.trade_review(points, capital, detail=True)
    if review.get("reason") or abs(review["unallocated"]) > .01:
        return None
    peak, drawdown, orders = capital, 0., []
    for point in points:
        if point["at"][11:16] == "15:00":
            value = point["equity"]
            if not isfinite(value) or value <= 0:
                return None
            peak = max(peak, value)
            drawdown = max(drawdown, 1 - value / peak)
        orders.extend(dict(e, at=point["at"]) for e in point["events"] if e["action"] in ("成交", "未成交"))
    fills = [e for e in orders if e["action"] == "成交"]
    metrics = dict(net=points[-1]["equity"] / capital - 1, maximumDrawdown=drawdown,
                   fills=len(fills), fees=money(sum(e["fee"] for e in fills)))
    return metrics, review, orders


def forward(db, versions, cutoff):
    """Read both books through a common, complete close. Never use an intraday mark as settlement."""
    if len(versions) != 2 or {v["control"] for v in versions} != {True, False}:
        return None
    legs, dates = [], []
    for version in sorted(versions, key=lambda v: v["control"]):
        account = db.execute("SELECT started FROM paper_account WHERE id=? AND lifecycle='RUNNING'",
                             (version["id"],)).fetchone()
        if not account:
            return None
        points = [json.loads(p) for p, in db.execute(
            "SELECT point FROM paper_point WHERE id=? AND at>? AND at<=? ORDER BY at LIMIT 2001",
            (version["id"], account[0], cutoff.isoformat()))]
        closes = [p["at"][:10] for p in points if p["at"][11:16] == "15:00"]
        if (not closes or len(points) > 2000 or closes[-1] != str(cutoff.date()) or (dates and dates != closes)
                or points[-1]["at"][11:16] != "15:00" or any(p["at"] > cutoff.isoformat() for p in points)):
            return None
        prior = previous_session(date.fromisoformat(closes[0]))
        if not prior or not str(prior) <= account[0][:10] <= closes[0]:
            return None
        dates = closes
        leg = settled_leg(points, version["capital"])
        if not leg:
            return None
        legs.append(leg)
    if not any(leg[2] for leg in legs):
        return None
    return evidence(dates[0], dates[-1], len(dates), *legs)
