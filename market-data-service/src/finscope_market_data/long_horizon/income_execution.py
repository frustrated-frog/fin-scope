"""Account adapter for the two historical transfer fee schedules before August 2015."""
from decimal import Decimal

from ..paper.engine import SLIPPAGE, money
from . import early_accounts, early_review, execution, ledger

CHANGE = "2015-08-01"


def costs(order, day, price, quantity, friction):
    amount = money(Decimal(str(price)) * quantity)
    current = execution.fees(day, amount, order.buy, friction)
    if day >= CHANGE:
        return amount, current
    gross = Decimal(str(amount))
    replaced = money(gross * Decimal(".00002"))
    transfer = money(quantity * Decimal(".0003") if order.code.startswith("6") else gross * Decimal(".0000255"))
    return amount, money(current - replaced + transfer)


def historical_fill(order, quote, day, cash, sellable, friction):
    # The caller has already checked both the general block reasons and the old ChiNext limits.
    price = round(quote.opening * (1 + (1 if order.buy else -1) * SLIPPAGE * friction), 4)
    quantity = min(order.quantity, quote.prior_volume // 100)
    reason = "CAPACITY"
    if not order.buy and sellable < quantity:
        quantity, reason = sellable, "T_PLUS_ONE"
    if order.buy or quantity < sellable:
        quantity = quantity // 100 * 100
    while quantity:
        gross, fee = costs(order, day, price, quantity, friction)
        if money(cash + (-gross if order.buy else gross) - fee) >= 0:
            return quantity, price, gross, fee, reason if quantity < order.quantity else None
        reason = "CASH"
        if not order.buy:
            break
        quantity -= 100
    return 0, 0., 0., 0., reason


class HistoricalAccount(early_review.ReviewedAccount):
    def _execute(self, today, order, bar, previous_volume, stats, changes):
        if today >= CHANGE or early_accounts.old_board_limit(today, order, bar):
            return super()._execute(today, order, bar, previous_volume, stats, changes)
        code = order.code
        quote = execution.Print(float(bar["opening"]), float(bar["previous"]), bool(bar["risk"] or bar["exit"]),
                                int(previous_volume))
        if execution.block(order, quote, today):
            return super()._execute(today, order, bar, previous_volume, stats, changes)
        pos = self.positions.get(code)
        sellable = sum(q for day, q in pos.lots if day < today) if pos and not order.buy else 0
        size, price, amount, fee, reason = historical_fill(order, quote, today, self.cash, sellable, self.friction)
        stats["requested"] += 1
        if size:
            stats.update(fills=1, traded=amount, fees=fee, slippage=abs(price - quote.opening) * size)
            delta = (-amount if order.buy else amount) - fee
            changes[code] += delta
            self.cash = money(self.cash + delta)
            if order.buy:
                self.positions.setdefault(code, ledger.Position()).add(today, size, amount + fee)
            else:
                pos.sell(size)
                if not pos.quantity:
                    del self.positions[code]
        if reason:
            stats["partial" if size else "rejected"] += 1
            stats[reason] += 1
        if self.audit:
            self.events.append(dict(day=today, code=code, signal=order.signal, kind="BUY" if order.buy else "SELL",
                                    planned=order.quantity, filled=size, price=price, opening=quote.opening,
                                    fee=fee, gross=amount, reason=reason))
