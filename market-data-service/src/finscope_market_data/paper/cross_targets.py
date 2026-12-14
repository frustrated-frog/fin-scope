"""Allocate dated portfolio targets in whole lots and track the amount left unfilled."""
from math import floor

from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE, execute_priced, money, trading_lot


def event_reason(event):
    return event.get("reason") or {
        "FILLED": "目标权重委托全部成交",
        "PARTIAL": "目标权重委托部分成交",
        "UNFILLED": "目标权重委托未成交",
    }.get(event.get("fillStatus"), event["action"])


lot = trading_lot


def adjustment_cost(before, after, price):
    if before == after:
        return 0.
    gross = abs(before - after) * price
    return max(MIN_COMMISSION, gross * COMMISSION_RATE) + gross * (SLIPPAGE + (SELL_TAX if before > after else 0.))


def allocations(book, weights, openings):
    """Minimize absolute target under-allocation with pooled cash and whole lots."""
    positions = book["positions"]
    quantities = {code: sum(q for _, q in pos["lots"]) for code, pos in positions.items()}
    equity = book["cash"] + book.get("dividendReceivable", 0) + sum(
        qty * openings.get(code, pos["price"]) for code, qty in quantities.items()
        for pos in (positions[code],)
    )
    budget = max(0., equity * sum(weights.values()))
    policy = book.get("crossAllocation")
    if policy:
        cash_limit = equity - book.get("dividendReceivable", 0.)
        for code in quantities.keys() - weights.keys():
            if code in openings:
                cash_limit -= adjustment_cost(quantities[code], 0, openings[code])
            else:
                cash_limit -= quantities[code] * positions[code]["price"]
    requested, candidates = {}, []
    for code, weight in sorted(weights.items()):
        target = max(0., equity * weight)
        price = openings.get(code)
        if price is None:
            budget -= target
            if policy:
                cash_limit -= max(target, quantities[code] * positions[code]["price"] if code in positions else 0.)
            continue
        size = trading_lot(code)
        unit = price * size
        units = floor(target / unit)
        before = quantities.get(code, 0)
        extra = unit
        if policy:
            units = min(units, max(0, floor(cash_limit / unit)))
            fee = adjustment_cost(before, units * size, price)
            while units and unit * units + fee > cash_limit + 1e-8:
                units -= 1
                fee = adjustment_cost(before, units * size, price)
            cash_limit -= units * unit + fee
            extra += adjustment_cost(before, (units + 1) * size, price) - fee
        requested[code] = units * size
        budget -= units * unit
        improvement = 2 * (target - units * unit) - unit
        if improvement > 0 and (not policy or (units + 1) * unit <= policy["maxWeight"] * equity + 1e-8):
            candidates.append((-improvement, code, unit, extra))
    for _, code, unit, extra in sorted(candidates):
        if unit <= budget + 1e-8 and (not policy or extra <= cash_limit + 1e-8):
            requested[code] += trading_lot(code)
            budget -= unit
            if policy:
                cash_limit -= extra
    # A price gap can lift the number of shares implied by a reduced weight.
    for code in book.get("crossReduceOnly", ()):
        if code in requested:
            requested[code] = min(quantities.get(code, 0), requested[code])
    if policy and "entryCap" in policy:
        code, cap = policy["entryCap"]
        if code in requested:
            unit = trading_lot(code)
            limit = floor((cap * equity + 1e-8) / (openings[code] * unit)) * unit
            requested[code] = min(limit, requested[code])
    # A staged take-profit is a quantity constraint. A gap or a stock distribution
    # must not turn a sale into a purchase. Leave the freed budget in cash.
    for code, reduction in (policy or {}).get("profitReductions", {}).items():
        if code in requested:
            requested[code] = min(requested[code], max(0, quantities.get(code, 0) - reduction))
    return quantities, requested


def trade(book, weights, bars, day, *, quote, capacity, reject, retry=None, bounds=None,
          opening_policy=None):
    openings = {code: quote(bar) for code, bar in bars.items()}
    held, targets = allocations(book, weights, openings)
    book.pop("lotDecisions", None)
    if opening_policy and retry is None:
        decisions = opening_policy(book, weights, held, targets, openings, day)
        if decisions:
            book["lotDecisions"] = decisions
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
    reductions = (book.get("crossAllocation") or {}).get("profitReductions", {})
    for event in trades:
        code = event["code"]
        if code in reductions and event["side"] == "SELL":
            reductions[code] = max(0, reductions[code] - event.get("quantity", 0))
    return trades, retained
