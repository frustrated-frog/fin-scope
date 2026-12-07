"""Allocate dated portfolio targets in whole lots and track the amount left unfilled."""
from math import floor

from .engine import SLIPPAGE, execute_priced, money


def event_reason(event):
    return event.get("reason") or {
        "FILLED": "目标权重委托全部成交",
        "PARTIAL": "目标权重委托部分成交",
        "UNFILLED": "目标权重委托未成交",
    }.get(event.get("fillStatus"), event["action"])


def lot(code):
    return 200 if code.startswith(("688", "689")) else 100


def allocations(book, weights, openings):
    """Minimize absolute target under-allocation with pooled cash and whole lots."""
    positions = book["positions"]
    quantities = {code: sum(q for _, q in pos["lots"]) for code, pos in positions.items()}
    equity = book["cash"] + book.get("dividendReceivable", 0) + sum(
        qty * openings.get(code, pos["price"]) for code, qty in quantities.items()
        for pos in (positions[code],)
    )
    budget = max(0., equity * sum(weights.values()))
    requested, candidates = {}, []
    for code, weight in sorted(weights.items()):
        target = max(0., equity * weight)
        price = openings.get(code)
        if price is None:
            budget -= target
            continue
        size = lot(code)
        unit = price * size
        units = floor(target / unit)
        requested[code] = units * size
        budget -= units * unit
        improvement = 2 * (target - units * unit) - unit
        if improvement > 0:
            candidates.append((-improvement, code, unit))
    for _, code, unit in sorted(candidates):
        if unit <= budget + 1e-8:
            requested[code] += lot(code)
            budget -= unit
    return quantities, requested


def trade(book, weights, bars, day, *, quote, capacity, reject, retry=None, bounds=None):
    openings = {code: quote(bar) for code, bar in bars.items()}
    held, targets = allocations(book, weights, openings)
    orders, retained = [], {}
    codes = weights.keys() | held.keys()
    if retry is not None:
        codes &= retry.keys()
    for code in sorted(codes):
        if code not in openings:
            side = retry.get(code) if retry is not None else ("SELL" if code not in weights else "BUY" if code not in held else None)
            if side:
                orders.append(dict(code=code, side=side, action="未成交", fillStatus="UNFILLED",
                                   reason="缺少本次开盘报价", quantityRequested=None, quantityRemaining=None,
                                   available=day.isoformat()))
                retained[code] = side
            continue
        before, after = held.get(code, 0), targets.get(code, 0)
        delta = after - before
        if not delta:
            continue
        side = "BUY" if delta > 0 else "SELL"
        if retry is not None and retry[code] != side:
            continue
        required = abs(delta)
        orders.append(dict(code=code, side=side, quantityRequested=required, maxShares=required,
                           budget=money(required * openings[code]), planAt=day.isoformat(),
                           available=day.isoformat()))
    trades = []
    for order in sorted(orders, key=lambda o: o["side"] != "SELL"):
        code, side = order["code"], order["side"]
        if "fillStatus" in order:
            trades.append(order)
            continue
        bar = bars[code]
        reason = reject(order, bar, day)
        if reason:
            event = dict(order, action="未成交", reason=reason)
        else:
            opening = openings[code]
            price = round(opening * (1 + SLIPPAGE if side == "BUY" else 1 - SLIPPAGE), 4)
            if bounds:
                low, high = bounds(bar)
                price = min(high, max(low, price))
            units, why = capacity(bar)
            event = execute_priced(book, order, opening, price, day, units, capacity_reason=why)
        quantity = event.get("quantity", 0)
        remaining = order["quantityRequested"] - quantity
        if remaining:
            retained[code] = side
        event.update(quantityRemaining=remaining, fillStatus=(
            "FILLED" if not remaining else "PARTIAL" if quantity else "UNFILLED"
        ))
        event["reason"] = event_reason(event)
        trades.append(event)
    for code in openings.keys() & book["positions"].keys():
        book["positions"][code].update(price=openings[code], pricedAt=day.isoformat())
    return trades, retained
