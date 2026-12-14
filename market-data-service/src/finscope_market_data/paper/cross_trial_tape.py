"""Use official daily marks and the same first raw five-minute window as forward accounts."""
from collections import defaultdict
from datetime import date

from ..providers.baostock_actions import BaostockActionProvider
from ..providers.base import ProviderError
from . import cross_live
from .alpha_daily import get, save
from .cross_daily_execution import DailyTape
from .cross_execution import ArchivedTape, complete_cash_date


class TrialDailyTape(DailyTape):
    """Resolve only holding dates needed by a trial. Keep research supplements separate from live inputs."""

    def __init__(self, root, days, required, start, end, fill):
        super().__init__(root, days, required)
        self.scope = (start, end)
        self.fill = fill
        self.checked = set()
        self.action_errors = {}

    def actions(self, code, day):
        current = super().actions(code, day)
        if code in self.checked or current == []:
            return current
        self.checked.add(code)
        start, end = self.scope
        path = self.root / "strategy-trials" / "actions" / f"{code}-{start}-{end}.json"
        record = get(path)
        symbol = code + (".SH" if code.startswith("6") else ".SZ")
        if self.fill:
            for _ in range(2):
                if record and not set(record["exDates"]) - {d["ex_date"] for d in record.get("dividends", [])}:
                    break
                try:
                    fresh = BaostockActionProvider().fetch(symbol, date.fromisoformat(start), date.fromisoformat(end))
                except ProviderError as exc:
                    if not record:
                        self.action_errors[code] = exc.error_type
                    continue
                if record and (record["exDates"] != fresh["exDates"] or
                               any(d not in fresh.get("dividends", []) for d in record.get("dividends", []))):
                    self.action_errors[code] = "CONFLICTING_ACTIONS"
                    return current
                record = fresh
                self.action_errors.pop(code, None)
                path.parent.mkdir(parents=True, exist_ok=True)
                save(path, record)
        if not record:
            return current
        if (record["instrumentCode"] != symbol or record["status"] != "COVERED"
                or (record["fromDate"], record["throughDate"]) != self.scope):
            raise ValueError("权益核验范围与研究不符")
        rights = self.rights.setdefault(code, [])
        rights.append((start, end, None, set(record["exDates"])))
        for ex in record["exDates"]:
            details = [a for a in record.get("dividends", []) if a["ex_date"] == ex]
            if details and start <= ex <= end:
                complete_cash_date(rights, ex, details)
                rights.append((ex, ex, details, set()))
        return super().actions(code, day)


class OpeningTape:
    def __init__(self, daily, days, *, fill=False):
        self.daily = daily
        self.days = days
        self.fill = fill
        self.attempts = set()
        self.minutes = ArchivedTape(daily.root, days[0], days[-1])
        self.gaps = defaultdict(set)
        self.by_book = defaultdict(set)

    def prepare(self, requests, fill):
        self.minutes.warm(requests, fill)

    def actions(self, code, day):
        return self.daily.actions(code, day)

    def closes(self, day, codes):
        return self.daily.closes(day, codes)

    def openings(self, day, codes):
        self.minutes.warm(dict.fromkeys(codes, [day]))
        bars = self.minutes.openings(day, codes)
        missing = codes - bars.keys()
        if self.fill and missing:
            # A changed fill can alter every later target. Resolve new gaps before the book advances.
            start = self.days.index(day)
            wanted = {c: self.days[start:start + 10] for c in missing if (c, day) not in self.attempts}
            if wanted:
                self.attempts.update((c, d) for c, dates in wanted.items() for d in dates)
                self.prepare(wanted, True)
                bars = self.minutes.openings(day, codes)
        return bars

    def match(self, book, target, raw, opening, retry):
        codes = target.keys() | book["positions"].keys()
        for code in codes - raw.keys():
            self.gaps[code].add(str(opening.date()))
            self.by_book[id(book)].add((str(opening.date()), code))
        return cross_live.match_targets(book, target, raw, opening, retry)
