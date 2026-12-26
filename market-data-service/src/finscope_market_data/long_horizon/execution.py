"""Signal-close quantities, raw next-open execution and historical costs. No live order path."""
from dataclasses import dataclass
from decimal import Decimal
from math import floor

from ..paper.engine import COMMISSION_RATE, MIN_COMMISSION, SLIPPAGE, money, trading_lot


@dataclass(frozen=True)
class Order:
    signal: str
    code: str
    quantity: int
    buy: bool


@dataclass(frozen=True)
class Print:
    opening: float
    reference: float
    risk: bool
    prior_volume: int


def plan(day, targets, prices, positions, equity, weight, band, *, legacy=False):
    """The current close fixes the order. Tomorrow's gap can only reduce affordable purchases."""
    held = {c: p.quantity for c, p in positions.items()}
    orders = [Order(day, c, q, False) for c, q in sorted(held.items()) if c not in targets]
    for code in targets:
        price = prices.get(code)
        if not price or price <= 0:
            continue
        current = held.get(code, 0)
        actual = current * price / equity
        if current and abs(weight - actual) <= band and (not legacy or actual <= weight):
            continue
        lot = trading_lot(code)
        desired = floor(equity * weight / (price * lot)) * lot
        if not desired and not current:
            orders.append(Order(day, code, 0, True))
            continue
        delta = desired - current
        quantity = abs(delta) // lot * lot if desired else current
        if quantity:
            orders.append(Order(day, code, quantity, delta > 0))
    return sorted(orders, key=lambda o: o.buy)


def fees(day, gross, buy, friction):
    amount = Decimal(str(gross))
    commission = money(friction * max(Decimal(str(MIN_COMMISSION)), amount * Decimal(str(COMMISSION_RATE))))
    transfer = money(amount * Decimal(".00002" if day < "2022-04-29" else ".00001"))
    stamp = 0. if buy else money(amount * Decimal(".001" if day < "2023-08-28" else ".0005"))
    return money(commission + transfer + stamp)


def limit_width(code, risk, day):
    if code.startswith(("30", "688", "689")):
        return .20
    if risk and day < "2026-07-06":
        return .05
    return .10


def block(order, quote, day):
    if order.signal >= day:
        raise ValueError("委托必须晚于信号日成交")
    if not order.quantity:
        return "BELOW_LOT"
    if quote.opening <= 0 or quote.reference <= 0:
        return "NO_OPEN"
    if order.buy and quote.risk:
        return "RISK"
    width = Decimal(str(limit_width(order.code, quote.risk, day)))
    reference = Decimal(str(quote.reference))
    if ((order.buy and quote.opening >= money(reference * (1 + width)))
            or (not order.buy and quote.opening <= money(reference * (1 - width)))):
        return "LIMIT"
    if not quote.prior_volume:
        return "NO_VOLUME"
    return None


def fill(order, quote, day, cash, sellable, friction):
    """Only the opening print, reference, risk status and previous volume can affect a fill."""
    reason = block(order, quote, day)
    if reason:
        return 0, 0., 0., 0., reason
    price = round(quote.opening * (1 + (1 if order.buy else -1) * SLIPPAGE * friction), 4)
    # Odd-lot liquidation can land exactly on half a cent. Multiply before rounding to cents.
    unit = Decimal(str(price))
    lot = trading_lot(order.code)
    capacity = quote.prior_volume // 100
    quantity = min(order.quantity, capacity)
    reason = "CAPACITY"
    if order.buy:
        quantity = quantity // lot * lot
        while quantity:
            gross = money(quantity * unit)
            if money(gross + fees(day, gross, True, friction)) <= cash:
                break
            quantity -= lot
            reason = "CASH"
    else:
        if sellable < quantity:
            quantity, reason = sellable, "T_PLUS_ONE"
        if quantity < sellable:
            quantity = quantity // lot * lot
    if not quantity:
        return 0, 0., 0., 0., reason
    gross = money(quantity * unit)
    charge = fees(day, gross, order.buy, friction)
    if not order.buy and money(gross + cash) < charge:
        return 0, 0., 0., 0., "CASH"
    return quantity, price, gross, charge, reason if quantity != order.quantity else None
