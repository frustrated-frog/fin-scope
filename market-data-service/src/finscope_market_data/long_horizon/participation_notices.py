"""Post-replay notice audit. Terms and issuer links are recorded in the 2026-12-28 review."""
from collections import Counter
from decimal import Decimal
from itertools import chain

from ..paper.engine import money
from . import analysis, early_review, ledger, market
from .verify import cents

# Record day, issue price (cents), entitlement per million shares. The archived reference
# matches the offer ratio, not the shares actually subscribed by all holders.
RIGHTS = {
    ("600118", "2013-08-14"): ("2013-08-05", 545, 300000),
    ("600089", "2017-06-09"): ("2017-05-31", 717, 156269),
    ("601108", "2022-04-12"): ("2022-03-30", 680, 300000),
}
HALT = "000552"
RECORD = "2022-04-08"
EX = "2022-04-11"
RESUME = "2022-04-25"
CASH = .05


def held(orders, code, record, through):
    shares = 0
    for event in orders:
        if event["code"] != code or event["day"] > through:
            continue
        qty = event.get("filled", 0)
        change = (qty if event["kind"] == "BUY" else -qty) + event.get("bonus", 0)
        if change and event["day"] > record:
            raise ValueError("登记后至除权开盘前的持仓发生变化")
        shares += change
    if shares <= 0:
        raise ValueError("未持有公告登记日的证券")
    return shares


def examine(book):
    """Return zero-credit rights events and the shares requiring a second cash replay."""
    counts, halted = Counter(), []
    for event in book["orders"]:
        kind, code, day = event["kind"], event["code"], event["day"]
        if kind not in analysis.ISSUES or kind == "BASIS_GAP":
            continue
        if kind == "WRITE_DOWN":
            raise ValueError("停牌减记不能以配股或除息解释")
        if event["credited"] or event["bonus"]:
            raise ValueError("待核事项已有权益入账")
        if (code, day) in RIGHTS:
            record, price, ratio = RIGHTS[code, day]
            numerator = cents(event["prior"]) * 1_000_000 + price * ratio
            reference = (numerator + (1_000_000 + ratio) // 2) // (1_000_000 + ratio)
            if kind != "UNEXPLAINED" or reference != cents(event["reference"]):
                raise ValueError("配股公告比例与原除权参考价不符")
            held(book["orders"], code, record, day)
            counts[code] += 1
        elif code == HALT:
            halted.append((day, kind, cents(event["prior"]), cents(event["reference"])))
        else:
            raise ValueError(f"{day} {code} 出现未复核的权益记录")
    if not halted:
        return counts, 0
    if halted != [(EX, "UNVERIFIED", 395, 0), (RESUME, "UNEXPLAINED", 395, 390)]:
        raise ValueError("停牌除息与复牌记录不匹配")
    return counts, held(book["orders"], HALT, RECORD, RESUME)


def validate_tape(tape):
    rows = tape.actions[EX, HALT]
    i, j = tape.days.index(EX), tape.days.index(RESUME)
    quotes = tape.bars[:, tape.codes.index(HALT)]
    if (tape.days[i-1] != RECORD or len(rows) != 1 or not rows[0]["verified"]
            or rows[0]["notice"] > RECORD or rows[0]["record"] != RECORD or rows[0]["ex"] != EX
            or rows[0]["cash"] != CASH or rows[0]["shares"] or quotes[i-1]["volume"] <= 0
            or quotes[i-1]["close"] != 3.95 or quotes[j]["previous"] != 3.90 or quotes[j]["volume"] <= 0
            or any(quotes[k][i:j].any() for k in ("opening", "close", "volume", "previous", "exit"))):
        raise ValueError("靖远煤电登记、分配或停复牌行情不符")


class CashReview(ledger.Account):
    """Apply reviewed distributions and exchanges without altering the frozen forward ledger."""

    def step(self, tape, columns, i, orders):
        # The ledger distributes first, then consumes this iterator before any market orders.
        swaps = getattr(tape, "exchanges", ())
        if swaps:
            today = tape.days[i]
            deliveries = (s for s in swaps if s.listing == today and s.source in self.positions)
            orders = chain(deliveries, orders)
        super().step(tape, columns, i, orders)

    def _execute(self, today, order, bar, previous_volume, stats, changes):
        if isinstance(order, market.StockExchange):
            self._exchange(order, stats, changes)
            return
        super()._execute(today, order, bar, previous_volume, stats, changes)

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
        self.positions.setdefault(target, ledger.Position()).add(terms.listing, issued, pos.cost)
        del self.positions[source]
        stats["exchanges"] += 1
        if self.audit:
            self.events.append(dict(day=terms.listing, code=source, kind="EXCHANGE", target=target,
                                    surrendered=pos.quantity, issued=issued, carried=carried))

    def _distribution(self, today, prior, code, pos, bar, terms, stats, changes):
        if code == HALT and today == EX:
            award = early_review.suspended_cash(terms, today, prior, pos.mark)
            if (not award or award != (Decimal(str(CASH)), 3.90) or prior != RECORD
                    or bar["previous"] or bar["close"] or bar["volume"] or bar["exit"]):
                raise ValueError("除息当天不能按公告确认停牌应收")
            gross, mark = award
            credit = money(pos.quantity * gross * Decimal(".8"))
            self.receivable = money(self.receivable + credit)
            changes[code] += credit
            stats["actions"] += 1
            self.events.append(dict(day=today, code=code, kind="HALT_CASH", prior=pos.mark,
                                    reference=mark, credited=credit, bonus=0))
            pos.mark = mark
            return
        if code == HALT and today == RESUME and pos.mark == bar["previous"] == 3.90 and not terms:
            self.events.append(dict(day=today, code=code, kind="RESUMED", prior=pos.mark,
                                    reference=pos.mark, credited=0., bonus=0))
            return
        super()._distribution(today, prior, code, pos, bar, terms, stats, changes)
