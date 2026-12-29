"""Apply the published data review identically to all five groups. No change to the original ledger."""
from dataclasses import replace
from decimal import Decimal
from zipfile import ZipFile

import numpy as np

from ..paper.engine import money
from . import early_supplement, income_execution, income_notices, income_prices, verify


def restore_previous(tape, row, factor):
    day, code = row["day"], row["code"]
    i, j = tape.days.index(day), tape.codes.index(code)
    before, after = row["before"], row["after"]
    if (not i or row["last"] != before or abs(before - after) != 1 or (day, code) in tape.actions
            or not np.isfinite(factor[i]) or not factor[i] > 0 or factor[i-1] != factor[i]):
        return False
    today, prior = tape.bars[i, j], tape.bars[i-1, j]
    if (prior["volume"] <= 0 or today["volume"] <= 0 or verify.cents(prior["close"]) != before):
        return False
    if not today["ex"] or verify.cents(today["previous"]) != after:
        raise ValueError("价限复核的原始参考价不符")
    today["previous"], today["ex"] = before / 100, False
    return True


def history(root, tape):
    tape = replace(income_notices.apply(tape), bars=tape.bars.copy())
    changes = income_prices.metadata(root)["result"]["limits"]["differences"]
    restored = []
    with ZipFile(early_supplement.verified_file(root)) as package:
        dates = early_supplement.read(package, "calendars/day.txt", 100_000).decode().splitlines()
        offset = dates.index(tape.days[0])
        if dates[offset:offset + len(tape.days)] != list(tape.days):
            raise ValueError("参考价复核的日历不一致")
        for row in changes:
            if row["day"] > tape.days[-1]:
                continue
            code = row["code"]
            symbol = code + (".SH" if code.startswith("6") else ".SZ")
            factor = early_supplement.column(package, symbol, "factor", offset, len(tape.days), len(dates))
            if restore_previous(tape, row, factor):
                restored.append(row)
    return replace(tape, sources=dict(tape.sources, restored=restored))


def check_limits(books, restored):
    """Every submitted order must give the same limit decision under both sources."""
    if not restored:
        return 0
    count = 0
    for group in books.values():
        for book in group.values():
            for event in book["orders"]:
                row = restored.get((event["day"], event["code"]))
                if not row or event["kind"] not in ("BUY", "SELL"):
                    continue
                price = verify.cents(event["opening"])
                buy = event["kind"] == "BUY"
                original = row["up" if buy else "down"]
                lower, upper = row["down"], row["up"]
                widths = [p for p in (5, 10, 20)
                          if (row["after"] * (100 + p) + 50) // 100 == upper
                          and (row["after"] * (100 - p) + 50) // 100 == lower]
                if len(widths) != 1:
                    raise ValueError("原始价格上下限不能确认")
                boundary = (row["before"] * (100 + (1 if buy else -1) * widths[0]) + 50) // 100
                blocked = (lambda v: price >= v) if buy else (lambda v: price <= v)
                if blocked(original) != blocked(boundary):
                    raise ValueError("修正参考价会改变委托的价限判定")
                count += 1
    return count


class RevisedAccount(income_execution.HistoricalAccount):
    def _distribution(self, today, prior, code, pos, bar, terms, stats, changes):
        reference = float(bar["previous"])
        if not terms and pos.mark == reference and not bar["ex"] and code not in self.adjusted_marks:
            return
        key = today, code
        rights = income_notices.RIGHTS.get(key)
        if rights and not terms and bar["close"] > 0 and rights == (verify.cents(pos.mark), verify.cents(reference)):
            stats["RIGHTS_DECLINED"] += 1
            self.events.append(dict(day=today, code=code, kind="RIGHTS_DECLINED", prior=pos.mark,
                                    reference=reference, credited=0., bonus=0))
            return
        if (key == ("2016-02-25", "000836") and pos.absent and pos.mark > 0
                and not any(bar[k] for k in ("close", "opening", "volume", "previous", "exit"))
                and len(terms or ()) == 1 and terms[0]["verified"] and terms[0]["ex"] == today
                and terms[0]["notice"] <= terms[0]["record"] == prior and not terms[0]["cash"]
                and terms[0]["shares"] == 2):
            bonus = pos.quantity * 2
            mark = money(Decimal(str(pos.mark)) / 3)
            self.events.append(dict(day=today, code=code, kind="HALT_BONUS", prior=pos.mark,
                                    reference=mark, credited=0., bonus=bonus))
            pos.add(today, bonus, 0.)
            pos.mark = self.adjusted_marks[code] = mark
            stats["actions"] += 1
            stats["haltBonus"] += 1
            return
        # The record day had no quote. The same position was held through the halt and on the ex day.
        if (key == ("2013-07-01", "600547") and pos.absent and bar["close"] > 0
                and len(terms or ()) == 1 and terms[0]["cash"] == .16 and not terms[0]["shares"]
                and terms[0]["notice"] <= prior and verify.cents(pos.mark) - 16 == verify.cents(reference)):
            pos.absent = 0
        super()._distribution(today, prior, code, pos, bar, terms, stats, changes)
