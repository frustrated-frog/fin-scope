"""Build dated cross-sections using the same financial joins as the research terminal."""
from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta
from math import isfinite

from ..research_features import HistoricalFeatures
from ..research_fundamentals import FinancialHistory
from ..research_panel import stock_key, valid_bar
from ..risk_factors import BENCHMARK


class CrossPanel:
    def __init__(self, root, store, first, end, *, close_prices=None):
        self.facts = FinancialHistory(root, first, end)
        self.members = {}
        for day, values in self.facts.valuations.items():
            if day >= first:
                self.members[day] = {
                    key: dict(code=code, name=name) for code, (name, *_) in values.items()
                    if (key := stock_key(code)) is not None and "ST" not in name.upper()
                }
        keys = set().union(*self.members.values())
        warmup = str(date.fromisoformat(first) - timedelta(days=120))
        self.prices = store.research_prices(keys | {BENCHMARK}, warmup, end)
        if close_prices:
            for key, bars in close_prices.items():
                if key in keys:
                    native = self.prices.setdefault(key, {})
                    for day, bar in bars.items():
                        if warmup <= day <= end and not valid_bar(native.get(day), False):
                            native[day] = bar
        self.index = {day: bar[1] for day, bar in self.prices.get(BENCHMARK, {}).items() if valid_bar(bar, True)}
        self.days = sorted(day for day in self.index if first <= day <= end)
        self.features = HistoricalFeatures(keys, sorted(self.index), self.prices, self.facts)
        self.versions = defaultdict(list)
        for row in self.facts.versions:
            self.versions[row["code"], row["period"]].append(row)

    def rows(self, day):
        members = self.members.get(day)
        if not members:
            return {}
        as_of = day + "T15:00:00"
        frame, filings = self.features.frame(members, day, as_of)
        result = {}
        for (key, features), filing in zip(frame.iterrows(), filings):
            if not valid_bar(self.prices.get(key, {}).get(day), False):
                continue
            row = {k: available(value) for k, value in features.items()}
            row["filing_age"] = row["earnings_yoy"] = None
            if filing:
                effective = date.fromisoformat(filing["effective"][:10])
                row["filing_age"] = (date.fromisoformat(day) - effective).days
                period = filing["period"]
                prior = str(int(period[:4]) - 1) + period[4:]
                old = self.versions[filing["code"], prior]
                i = bisect_right(old, as_of, key=lambda item: item["effective"])
                base = old[i - 1]["profit"] if i else None
                if base is not None and base > 0 and filing["profit"] is not None:
                    row["earnings_yoy"] = available(filing["profit"] / base - 1)
            result[key[3:]] = row
        return result

    def close(self, day, code):
        bar = self.prices.get(stock_key(code), {}).get(day)
        return bar[1] if valid_bar(bar, False) else None


def available(value):
    if isinstance(value, str):
        return value
    return float(value) if value is not None and isfinite(value) else None


def period(day, cadence):
    d = date.fromisoformat(day)
    if cadence == "MONTHLY":
        return day[:7]
    if cadence == "WEEKLY":
        return tuple(d.isocalendar()[:2])
    return day
