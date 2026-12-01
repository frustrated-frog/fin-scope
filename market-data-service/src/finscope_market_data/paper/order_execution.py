"""Parent schedules and child matching for simulated portfolios and research replays."""

from math import ceil, sqrt
from typing import Literal

from .engine import INTERVAL, execute, money

Algorithm = Literal["Immediate", "TWAP", "VWAP", "POV"]


def volume_profile(days, clocks, last_day, start, count):
    """Mean window-normalized shares from at most twenty complete measured sessions."""
    curves = []
    for day in sorted((d for d in days if d <= last_day), reverse=True):
        values = days[day]
        if len(values) != len(clocks):
            continue
        window = values[start:start + count]
        total = sum(window)
        if not total:
            continue
        curves.append([v / total for v in window])
        if len(curves) == 20:
            break
    return ([sum(slot) / len(curves) for slot in zip(*curves)] if curves else None), len(curves)


def shares(book, code):
    return sum(q for _, q in book["positions"].get(code, {}).get("lots", []))


def equity(book, marks):
    return money(
        book["cash"]
        + book.get("dividendReceivable", 0)
        + sum(shares(book, c) * marks[c] for c in book["positions"])
    )


def match_child(
    book, code, side, amount, bar, end, query, available, fee_limit=0, prior_volume=0, approve=None
):
    if amount <= 0:
        return dict(action="等待", reason="本时段排程未达到下一交易单位")
    if not bar or bar.estimated or bar.volume is None:
        return dict(action="未成交", reason="缺少行情或实测成交量")
    # Submit size before seeing the execution bar. Impact is a scenario against prior measured volume.
    impact = (
        query.impactBps / 10000 * sqrt(min(1.0, amount / prior_volume))
        if prior_volume
        else query.impactBps / 10000
    )
    order = dict(
        code=code,
        side=side,
        maxShares=amount,
        planAt=(end - INTERVAL).isoformat(),
        available=(end - INTERVAL).isoformat(),
        maxFeeBps=fee_limit,
    )
    return execute(
        book,
        order,
        bar,
        end,
        participation=query.participation,
        extra_slippage=impact,
        liquidity_left=available,
        approve=approve,
    )



def scheduled_quantity(method, quantity, filled, lot, slot, slots, prior_volume, participation, profile=None):
    """Cumulative child order schedule using only volume known before the execution bar."""
    if method == "VWAP" and profile:
        target = ceil(quantity * sum(profile[:slot]) / sum(profile) / lot) * lot
    elif method in ("TWAP", "VWAP"):
        target = ceil(quantity / lot * slot / slots) * lot
    elif method == "POV":
        target = filled + int((prior_volume or 0) * participation / lot) * lot
    else:
        target = quantity
    return min(quantity - filled, max(0, target - filled))
