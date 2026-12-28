"""A continuous, self-financing account. Distributions never create spendable cash."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from math import floor

from ..paper.engine import money
from .execution import Print, fill


@dataclass
class Position:
    quantity: int = 0
    cost: float = 0.
    lots: list = field(default_factory=list)
    mark: float = 0.
    missing: int = 0
    absent: int = 0
    exiting: bool = False

    def add(self, day, quantity, cost):
        self.lots.append((day, quantity))
        self.quantity += quantity
        self.cost += cost

    def sell(self, quantity):
        self.cost *= (self.quantity - quantity) / self.quantity
        self.quantity -= quantity
        while quantity:
            day, size = self.lots[0]
            if size > quantity:
                self.lots[0] = day, size - quantity
                break
            quantity -= self.lots.pop(0)[1]

    def info(self, day):
        held = (date.fromisoformat(day) - date.fromisoformat(self.lots[0][0])).days
        return dict(stale=self.missing > 0, holdingCalendarDays=held, price=self.mark,
                    averageCost=self.cost / self.quantity)


def entitlement(pos, terms, day, prior_day, reference, has_marker):
    """Distribution per share comes exclusively from declared terms, never the reference gap."""
    before = pos.mark
    if not terms:
        if has_marker or (reference > 0 and before > 0 and abs(before - reference) > .005001):
            return 0., 0, "UNEXPLAINED"
        return 0., 0, None
    if (reference <= 0 or before <= 0 or pos.absent
            or not all(t["verified"] and t["record"] == prior_day and t["ex"] == day for t in terms)):
        return 0., 0, "UNVERIFIED"
    cash = sum(Decimal(str(t["cash"])) for t in terms)
    shares = sum(t["shares"] for t in terms)
    expected = (before - float(cash)) / (1 + shares)
    # Distributions may exclude repurchased shares. Flag basis differences separately.
    if abs(expected - reference) <= .005001:
        kind = "MATCH"
    elif expected < reference < before:
        kind = "BASIS_GAP"
    else:
        return 0., 0, "CONFLICT"
    return money(pos.quantity * cash * Decimal(".8")), floor(pos.quantity * shares + 1e-8), kind


class Account:
    def __init__(self, capital, *, friction=1, audit=True):
        if capital <= 0 or friction not in (1, 2):
            raise ValueError("研究账户本金或摩擦倍数无效")
        self.friction = friction
        self.cash = self.equity = float(capital)
        self.receivable = 0.
        self.positions = {}
        self.audit = audit
        self.curve = []
        self.events = []
        self.contributions = []

    def _distribution(self, today, prior, code, pos, bar, terms, stats, changes):
        reference = float(bar["previous"])
        credited, bonus, kind = entitlement(pos, terms, today, prior, reference, bool(bar["ex"]))
        if kind is None:
            return
        if kind in ("MATCH", "BASIS_GAP"):
            stats["actions"] += 1
            stats["basisGaps"] += int(kind == "BASIS_GAP")
            self.receivable = money(self.receivable + credited)
            changes[code] += credited
            if bonus:
                pos.add(today, bonus, 0.)
        else:
            stats["unresolved"] += 1
        if self.audit:
            self.events.append(dict(day=today, code=code, kind=kind, prior=pos.mark, reference=reference,
                                    credited=credited, bonus=bonus))

    def _execute(self, today, order, bar, previous_volume, stats, changes):
        code = order.code
        quote = Print(float(bar["opening"]), float(bar["previous"]), bool(bar["risk"] or bar["exit"]),
                      int(previous_volume))
        pos = self.positions.get(code)
        sellable = sum(q for day, q in pos.lots if day < today) if pos and not order.buy else 0
        quantity, price, gross, charge, reason = fill(order, quote, today, self.cash, sellable, self.friction)
        stats["requested"] += 1
        if quantity:
            stats["fills"] += 1
            stats["traded"] += gross
            stats["fees"] += charge
            stats["slippage"] += abs(price - quote.opening) * quantity
            delta = (-gross if order.buy else gross) - charge
            changes[code] += delta
            self.cash = money(self.cash + delta)
            if order.buy:
                self.positions.setdefault(code, Position()).add(today, quantity, gross + charge)
            else:
                pos.sell(quantity)
                if not pos.quantity:
                    del self.positions[code]
        if reason:
            stats["partial" if quantity else "rejected"] += 1
            stats[reason] += 1
        if self.audit:
            self.events.append(dict(day=today, code=code, kind="BUY" if order.buy else "SELL", signal=order.signal,
                                    planned=order.quantity, filled=quantity, price=price, opening=quote.opening,
                                    fee=charge, gross=gross, reason=reason))

    def _exchange(self, terms, stats, changes):
        source, target = terms.source, terms.target
        pos = self.positions[source]
        if (pos.mark <= 0 or not pos.missing or pos.exiting
                or any(day > terms.record for day, _ in pos.lots)):
            raise ValueError("换股需要冻结且尚未减记的登记日持仓")
        whole, remainder = divmod(pos.quantity * terms.numerator, terms.denominator)
        issued = whole + int(bool(remainder) and terms.extra)
        if not issued:
            raise ValueError("换股后无整股，不能自行折现")
        # Carry the frozen value across codes. Only the change to the recipient's close is P&L.
        carried = money(pos.quantity * pos.mark)
        changes[source] += carried
        changes[target] -= carried
        self.positions.setdefault(target, Position()).add(terms.listing, issued, pos.cost)
        del self.positions[source]
        stats["exchanges"] += 1
        if self.audit:
            self.events.append(dict(day=terms.listing, code=source, kind="EXCHANGE", target=target,
                                    surrendered=pos.quantity, issued=issued, carried=carried))

    def _mark(self, today, code, pos, bar, stats):
        present = bar["close"] > 0
        pos.absent = 0 if present else pos.absent + 1
        pos.missing = 0 if present and bar["volume"] > 0 else pos.missing + 1
        if present:
            pos.mark = float(bar["close"])
            pos.exiting = bool(bar["exit"])
        elif pos.mark > 0 and (pos.absent >= 20 or pos.exiting):
            if self.audit:
                self.events.append(dict(day=today, code=code, kind="WRITE_DOWN", loss=pos.mark * pos.quantity))
            pos.mark = 0.
            stats["writeDowns"] += 1
        if pos.missing:
            stats["stale"] += 1
            stats["longGaps"] += int(pos.missing >= 20)
        return pos.quantity * pos.mark

    def step(self, tape, columns, i, orders):
        today, prior = tape.days[i], tape.days[i - 1]
        bars, previous = tape.bars[i], tape.bars[i - 1]
        stats, changes = Counter(), Counter()
        for code, pos in self.positions.items():
            changes[code] -= pos.mark * pos.quantity
            terms = tape.actions.get((today, code))
            self._distribution(today, prior, code, pos, bars[columns[code]], terms, stats, changes)
        for swap in getattr(tape, "exchanges", ()):
            if swap.listing == today and swap.source in self.positions:
                self._exchange(swap, stats, changes)
        for order in orders:
            j = columns[order.code]
            self._execute(today, order, bars[j], previous["volume"][j], stats, changes)
        market, largest = 0., 0.
        for code, pos in self.positions.items():
            value = self._mark(today, code, pos, bars[columns[code]], stats)
            market += value
            largest = max(largest, value)
            changes[code] += value
        value = money(self.cash + self.receivable + market)
        if (self.cash < 0 or value <= 0 or abs(value - self.equity - sum(changes.values())) > .011):
            raise ValueError(f"{today} 现金或逐股损益不平")
        if self.audit:
            self.contributions.append(dict(changes))
        self.curve.append(dict(day=today, equity=value, cash=self.cash, receivable=self.receivable,
                               exposure=market / value, largest=largest / value, holdings=len(self.positions),
                               turnover=stats["traded"] / self.equity, **stats))
        self.equity = value
