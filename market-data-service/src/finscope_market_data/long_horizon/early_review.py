"""Ex-date corrections using only contemporaneous price limits and verified distributions."""
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from zipfile import ZipFile

import numpy as np

from ..paper.engine import money
from . import early_accounts, early_supplement as supplement

# Announced ex days, previous raw close and exchange reference (cents). No subscription in any book.
RIGHTS = {("2020-03-31", "002884"): (1589, 1401), ("2020-12-17", "600919"): (593, 562)}
EVENTS = ("HALT_CASH", "RESUMED", "RIGHTS_DECLINED")


def implied(up, down, width):
    top, bottom = (np.rint(np.where(np.isfinite(x), x, 0.) * 100).astype(np.int64) for x in (up, down))
    # If both tick calculations land on .5, both round up. Their integer midpoint still recovers the tick.
    reference = (top + bottom) // 2
    valid = ((reference > 0) & (top == (reference * (100 + width) + 50) // 100)
             & (bottom == (reference * (100 - width) + 50) // 100))
    return reference, valid


def review_column(code, days, bars, up, down):
    wide = code.startswith(("688", "689")) | ((days >= early_accounts.REFORM) & code.startswith("30"))
    ticks, valid = implied(up, down, np.where(wide, 20, np.where(bars["risk"], 5, 10)))
    current = np.rint(bars["previous"] * 100).astype(np.int64)
    active = (bars["volume"] > 0) & (current > 0)
    possible = active & valid
    changes = []
    for i in np.flatnonzero(possible & (ticks != current)):
        prior = np.flatnonzero(bars["volume"][:i] > 0)
        if not len(prior):
            continue
        close = int(round(bars["close"][prior[-1]] * 100))
        changes.append(dict(code=code, day=str(days[i]), before=int(current[i]), after=int(ticks[i]),
                            up=int(round(up[i] * 100)), down=int(round(down[i] * 100)), last=close))
        bars["previous"][i] = ticks[i] / 100
        bars["ex"][i] = ticks[i] != close
    return Counter(active=int(active.sum()), paired=int(possible.sum())), changes


def corrected(root, tape):
    days = np.array(tape.days)
    bars = tape.bars.copy()
    counts, differences = Counter(), []
    with ZipFile(supplement.verified_file(root)) as package:
        calendar = supplement.read(package, "calendars/day.txt", 100_000).decode().splitlines()
        offset = calendar.index(tape.days[0])
        if calendar[offset:offset + len(days)] != list(tape.days):
            raise ValueError("价限核对日期不符")
        for j, code in enumerate(tape.codes):
            symbol = code + (".SH" if code.startswith("6") else ".SZ")
            limits = (supplement.column(package, symbol, key, offset, len(days), len(calendar))
                      for key in ("up_limit", "down_limit"))
            coverage, changes = review_column(code, days, bars[:, j], *limits)
            counts.update(coverage)
            differences.extend(changes)
    if counts["paired"] < counts["active"] * .99:
        raise ValueError("价限复核覆盖不足")
    audit = dict(**counts, differences=differences)
    return replace(tape, bars=bars, sources=dict(tape.sources, bounds=audit)), audit


def suspended_cash(terms, today, prior, price):
    if not terms or not all(t["verified"] and t["ex"] == today and t["record"] == prior and t["notice"] <= prior
                            and t["cash"] > 0 and not t["shares"] for t in terms):
        return None
    gross = sum(Decimal(str(t["cash"])) for t in terms)
    mark = money(Decimal(str(price)) - gross)
    return (gross, mark) if mark > 0 else None


class ReviewedAccount(early_accounts.EarlyAccount):
    def __init__(self, capital, *, friction=1, audit=True):
        super().__init__(capital, friction=friction, audit=audit)
        self.adjusted_marks = {}

    def _distribution(self, today, prior, code, pos, bar, terms, stats, changes):
        reference = float(bar["previous"])
        if not bar["close"] and not reference and not bar["exit"]:
            award = suspended_cash(terms, today, prior, pos.mark)
            if award:
                gross, mark = award
                credited = money(pos.quantity * gross * Decimal(".8"))
                self.receivable = money(self.receivable + credited)
                changes[code] += credited
                stats["actions"] += 1
                stats["haltCash"] += 1
                self.adjusted_marks[code] = mark
                self.events.append(dict(day=today, code=code, kind="HALT_CASH", prior=pos.mark,
                                        reference=mark, credited=credited, bonus=0))
                pos.mark = mark
                return
        if bar["close"] > 0:
            expected = self.adjusted_marks.pop(code, None)
            kind = None
            if expected and not terms and reference == expected == pos.mark:
                kind = "RESUMED"
            rights = RIGHTS.get((today, code))
            if rights and not terms and rights == (round(pos.mark * 100), round(reference * 100)):
                kind = "RIGHTS_DECLINED"
            if kind:
                stats[kind] += 1
                self.events.append(dict(day=today, code=code, kind=kind, prior=pos.mark,
                                        reference=reference, credited=0., bonus=0))
                return
        super()._distribution(today, prior, code, pos, bar, terms, stats, changes)
