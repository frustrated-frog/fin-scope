"""Use official daily marks and the same first raw five-minute window as forward accounts."""
from collections import defaultdict
from datetime import date
from types import SimpleNamespace

from ..providers.baostock_actions import BaostockActionProvider
from ..providers.baostock_suspensions import BaostockSuspensionProvider
from ..providers.base import ProviderError
from . import cross_live
from .alpha_daily import get, save
from .cross_daily_execution import DailyTape
from .cross_execution import ArchivedTape, complete_cash_date, valid_open


def verified_action_windows(root, scope, code, *, include_exact=False):
    """Only fully identified local windows can prove an empty ex-date."""
    folder = root / "strategy-trials" / "actions"
    symbol = code + (".SH" if code.startswith("6") else ".SZ")
    if not include_exact and (folder / f"{code}-{scope[0]}-{scope[1]}.json").exists():
        return
    for path in sorted(folder.glob(f"{code}-????-??-??-????-??-??.json")):
        start, end = path.name[7:17], path.name[18:28]
        if (not include_exact and (start, end) == scope) or end < scope[0] or start > scope[1]:
            continue
        row = get(path)
        if (not isinstance(row, dict) or row.get("source") != BaostockActionProvider.source
                or row.get("instrumentCode") != symbol or row.get("status") != "COVERED"
                or row.get("fromDate") != start or row.get("throughDate") != end
                or not isinstance(row.get("exDates"), list)):
            continue
        if (date.fromisoformat(start).isoformat() == start and date.fromisoformat(end).isoformat() == end
                and all(start <= date.fromisoformat(d).isoformat() <= end for d in row["exDates"])
                and all(item["ex_date"] in row["exDates"] for item in row.get("dividends", []))):
            yield row


class TrialDailyTape(DailyTape):
    """Resolve only holding dates needed by a trial. Keep research supplements separate from live inputs."""

    def __init__(self, root, days, required, start, end, fill, *, local_only=False):
        super().__init__(root, days, required, local_only=local_only)
        self.scope = (start, end)
        self.fill = fill
        self.checked = set()
        self.action_errors = {}
        self.overlaps = {}
        self.empty_evidence = {}

    def covered_without_event(self, code, day):
        """An overlapping archive can prove a single empty day, never the rest of the trial."""
        if not self.scope[0] <= day <= self.scope[1]:
            return False
        if code not in self.overlaps:
            self.overlaps[code] = list(self.verified_windows(code))
        matches = [row for row in self.overlaps[code] if row["fromDate"] <= day <= row["throughDate"]]
        if not matches or any(day in row["exDates"] for row in matches):
            return False
        for start, end, items, dates in self.rights.get(code, ()):
            if start <= day <= end and (day in dates or any(item["ex_date"] == day for item in items or [])):
                return False
        self.empty_evidence[f"{day}/{code}"] = {
            key: matches[0][key] for key in ("instrumentCode", "source", "fromDate", "throughDate")
        }
        return True

    def verified_windows(self, code):
        return verified_action_windows(self.root, self.scope, code)

    def actions(self, code, day):
        current = super().actions(code, day)
        if current is None and self.covered_without_event(code, day):
            return []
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
                    if not exc.retryable:
                        break
                    continue
                if record:
                    if record["exDates"] != fresh["exDates"]:
                        self.action_errors[code] = "CONFLICTING_ACTIONS"
                        return current
                    # A provider can return ex-dates without the separate dividend response.
                    known = {d["ex_date"]: d for d in record.get("dividends", [])}
                    for item in fresh.get("dividends", []):
                        if known.setdefault(item["ex_date"], item) != item:
                            self.action_errors[code] = "CONFLICTING_ACTIONS"
                            return current
                    if known:
                        fresh["dividends"] = list(known.values())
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
        self.suspensions = {}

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
        day = str(opening.date())
        suspended = self.suspensions.get(day, {})
        for code in codes - raw.keys() - suspended.keys():
            self.gaps[code].add(str(opening.date()))
            self.by_book[id(book)].add((str(opening.date()), code))
        events, remaining = cross_live.match_targets(book, target, raw, opening, retry)
        for event in events:
            if event["code"] in suspended:
                event["reason"] = "当日停牌，无法成交"
        return events, remaining


class VerifiedOpeningTape(OpeningTape):
    """Use independently confirmed suspension marks only at settlement, never as executable quotes."""

    def __init__(self, daily, days, *, fill=False):
        super().__init__(daily, days, fill=fill)
        self.checked = set()
        self.frozen_openings = {}
        self.captured_openings = {}

    def verify(self, day, codes):
        directory = self.daily.root / "strategy-trials" / "suspensions"
        provider = BaostockSuspensionProvider()
        for code in sorted(codes - self.daily.sessions.get(day, {}).keys()):
            if (day, code) in self.checked:
                continue
            self.checked.add((day, code))
            symbol = code + (".SH" if code.startswith("6") else ".SZ")
            path = directory / f"{symbol}-{day}.json"
            payload = get(path)
            if payload is None and self.fill:
                try:
                    payload = provider.fetch(symbol, date.fromisoformat(day))
                except ProviderError:
                    continue
                if payload:
                    directory.mkdir(exist_ok=True, parents=True)
                    save(path, payload)
            price = provider.confirmed_close(payload, symbol, day)
            if price is not None:
                self.suspensions.setdefault(day, {})[code] = price
        return self.suspensions.get(day, {})

    def openings(self, day, codes):
        suspended = self.verify(day, codes)
        if codes & suspended.keys():
            self.minutes.warm(dict.fromkeys(codes & suspended.keys(), [day]))
            if self.minutes.openings(day, codes & suspended.keys()):
                raise ValueError("停牌记录与五分钟成交行情冲突")
        frozen = self.frozen_openings.get(day, {})
        if suspended.keys() & frozen.keys() & codes:
            raise ValueError("冻结五分钟行情与停牌记录冲突")
        bars = super().openings(day, codes - suspended.keys() - frozen.keys())
        for code in codes & frozen.keys():
            if not valid_open(frozen[code]):
                raise ValueError("冻结五分钟行情无效")
            bars[code] = SimpleNamespace(**{k: frozen[code][k] for k in ("open", "high", "low", "close", "volume")})
        self.captured_openings.setdefault(day, {}).update({c: vars(b).copy() for c, b in bars.items()})
        return bars

    def closes(self, day, codes):
        marks = super().closes(day, codes)
        suspended = self.verify(day, codes)
        for code in codes & suspended.keys():
            marks[code] = SimpleNamespace(close=suspended[code])
        return marks
