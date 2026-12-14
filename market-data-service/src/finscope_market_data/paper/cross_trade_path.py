"""Closing P&L paths and ex-post price observations, never inputs to an order."""
from collections import defaultdict
from datetime import date
from statistics import fmean

from ..forecast.trading_calendar import consecutive_observed_sessions
from .engine import money

HORIZONS = (1, 3, 5)


def _costs(trade, fills):
    for event in fills:
        trade["fills"] += 1
        if event.get("executionOpen") is None:
            trade["slippage"] = None
        elif trade["slippage"] is not None:
            change = event["price"] - event["executionOpen"]
            side = 1 if event["side"] == "BUY" else -1
            trade["slippage"] = money(trade["slippage"] + money(side * change * event["quantity"]))
        if event["side"] == "SELL" and "stampTax" not in event:
            trade["tax"] = None
        elif trade["tax"] is not None:
            trade["tax"] = money(trade["tax"] + event.get("stampTax", 0.))


def _append(trade, stock, point, fills):
    day, code = point["at"][:10], stock["code"]
    income = point.get("earnedCash", {}).get(code, 0.)
    trade["net"] = money(trade["net"] + stock["net"] + income)
    trade["dividends"] = money(trade["dividends"] + income)
    trade["fees"] = money(trade["fees"] + stock["fees"])
    trade["days"] += 1
    _costs(trade, fills)
    trade["commission"] = money(trade["fees"] - trade["tax"]) if trade["tax"] is not None else None
    trade["peak"] = max(trade["peak"], trade["net"])
    trade["trough"] = min(trade["trough"], trade["net"])
    trade["giveback"] = money(trade["peak"] - trade["net"]) if trade["peak"] > 0 else 0.
    trade["path"].append([day, trade["net"], point["holdings"].get(code, 0)])
    if code not in point["holdings"]:
        trade["end"] = day


def episodes(points, daily):
    active, trades = {}, []
    for point in points:
        day = point["at"][:10]
        fills = defaultdict(list)
        for event in point["events"]:
            if event["action"] == "成交":
                fills[event["code"]].append(event)
        for stock in daily[day]["stocks"]:
            code = stock["code"]
            if code not in active:
                trade = dict(code=code, start=day, days=0, net=0., fees=0., dividends=0., fills=0,
                             tax=0., slippage=0., peak=0., trough=0., path=[])
                active[code] = trade
                trades.append(trade)
            trade = active[code]
            _append(trade, stock, point, fills[code])
            if trade["days"] == 1:
                trade["firstClose"] = trade["net"]
            if "end" in trade:
                del active[code]
    return trades


def _move(panel, days, code, i, offset, *, opening=False):
    """Use like-for-like adjusted quotes, without crossing a sample boundary or a session gap."""
    j = i + offset
    if not 0 <= j < len(days):
        return None
    for k in range(min(i, j), max(i, j)):
        if not consecutive_observed_sessions(date.fromisoformat(days[k]), date.fromisoformat(days[k + 1])):
            return None
    base = panel.opening(days[i], code)
    mark = (panel.opening if opening else panel.close)(days[j], code)
    if not base or not mark:
        return None
    return round(mark / base - 1, 8)


def _basket(panel, days, codes, i, offset):
    moves = [_move(panel, days, c, i, offset) for c in codes]
    if not moves or None in moves:
        return None
    return fmean(moves)


def observations(trades, days, panel, skipped):
    """Compare equal-weight same-day entry/exit baskets. No fictitious one-to-one switches."""
    entered, exited = defaultdict(list), defaultdict(list)
    indexes = {day: i for i, day in enumerate(days)}
    for trade in trades:
        code, start = trade["code"], trade["start"]
        entered[start].append(code)
        trade["entryChange"] = [_move(panel, days, code, indexes[start], h, opening=True)
                                for h in (-1, *HORIZONS)]
        if "end" in trade:
            day = trade["end"]
            exited[day].append(code)
            trade["afterExit"] = [_move(panel, days, code, indexes[day], h) for h in HORIZONS]
    reviews = []
    for i, day in enumerate(days):
        buys, sales = entered[day], exited[day]
        alternative = skipped.get(days[i - 1]) if i else None
        if not buys or not (sales or alternative):
            continue
        row = dict(day=day, buys=buys, sales=sales, alternative=alternative)
        for key, codes in (("bought", buys), ("held", sales), ("missed", [alternative] if alternative else [])):
            row[key] = [_basket(panel, days, codes, i, h) for h in HORIZONS]
        reviews.append(row)
    return reviews


def summarize(trades, change):
    closed = [t for t in trades if "end" in t]
    realized = money(sum(t["net"] for t in closed))
    opened = money(sum(t["net"] for t in trades if "end" not in t))
    losses = sorted((t for t in closed if t["net"] < 0), key=lambda t: t["net"])
    return dict(closed=len(closed), wins=sum(t["net"] > 0 for t in closed), closedNet=realized,
                openPositions=len(trades) - len(closed), openNet=opened, unallocated=money(change - realized - opened),
                lossFromEntry=sum(t["peak"] == 0 for t in losses), turnedLoss=sum(t["peak"] > 0 for t in losses),
                feeLoss=sum(money(t["net"] + t["fees"]) >= 0 for t in losses),
                giveback=money(sum(t["giveback"] for t in closed)),
                worst=[{k: v for k, v in t.items() if k != "path"} for t in losses[:3]])
