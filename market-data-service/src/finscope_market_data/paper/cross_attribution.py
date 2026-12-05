"""Replay-account contribution by security and point-in-time industry and size."""
from collections import Counter
from statistics import median

from ..research_fundamentals import FinancialHistory
from . import forward_attribution


class Attribution:
    def __init__(self, history, days, first, last, capital, *, groupers=None):
        self.history = history
        self.previous = dict(zip(days[1:], days))
        self.first, self.last, self.capital = first, last, capital
        self.opening = [None, None]
        self.groupers = groupers or {}
        dimensions = ("stocks", "industries", "sizes", *self.groupers)
        self.groups = [{k: Counter() for k in dimensions} for _ in range(2)]
        self.unallocated = [0., 0.]
        self.opening_equity = [None, None]
        self.closing_equity = [None, None]
        self.unpriced = [0, 0]
        self.metadata = {}

    def record(self, i, day, book, close, fills):
        if day > self.last:
            return
        previous_close = self.opening[i]
        forward_attribution.record_marks(book, close)
        self.opening[i] = close
        if day < self.first:
            return
        prior = self.previous.get(day)
        before = previous_close["equity"] if previous_close else self.capital
        if self.opening_equity[i] is None:
            self.opening_equity[i] = before
        self.closing_equity[i] = close["equity"]
        self.unpriced[i] += len(close["stale"])
        change = close["equity"] - before
        detail = forward_attribution.summarize(
            [{"events": fills}, close], previous_close, self.capital, change, sum(fill.get("fee", 0) for fill in fills)
        )
        if detail["stocks"] is None:
            self.unallocated[i] += change
            return
        industries, caps, cut = self.reference(prior)
        for point in detail["stocks"]:
            code = point["code"]
            group = industries.get(code) or "行业未知"
            size = caps.get(code)
            label = "市值未知" if size is None or cut is None else ("小市值半组" if size <= cut else "大市值半组")
            for dim, key in (("stocks", code), ("industries", group), ("sizes", label)):
                self.groups[i][dim][key] += point["net"]
            for dimension, classify in self.groupers.items():
                self.groups[i][dimension][classify(code, prior)] += point["net"]
        self.unallocated[i] += detail["receivableChange"] + detail["residual"]

    def reference(self, prior):
        if prior not in self.metadata:
            caps = {code: v[1] for code, v in self.history.valuations.get(prior, {}).items() if v[1] and v[1] > 0}
            self.metadata[prior] = (self.history.industries(prior) if prior else {}, caps, median(caps.values()) if caps else None)
        return self.metadata[prior]

    def result(self):
        rows = []
        for i in range(2):
            base, end = self.opening_equity[i], self.closing_equity[i]
            changes = {dim: [dict(key=k, contribution=v / base) for k, v in sorted(counts.items(), key=lambda pair: pair[1])]
                       if base else [] for dim, counts in self.groups[i].items()}
            rows.append(dict(net=end / base - 1 if base else None, carriedMarks=self.unpriced[i],
                             unallocated=self.unallocated[i] / base if base else None, **changes))
        return dict(start=self.first, end=self.last, strategy=rows[0], control=rows[1])


def october(root, study):
    from . import cross_execution
    from types import SimpleNamespace

    prior = study.get("quoteAudit")
    sample = study.get("holdout")
    if not prior or not sample or not sample.get("decisions"):
        return None
    first = next((d for d in prior["indexCurve"] if d.startswith("2026-10")), None)
    if not first:
        return None
    last = max(d for d in prior["indexCurve"] if d.startswith("2026-10"))
    history = FinancialHistory(root, prior["start"], last)
    days = [p[0] for p in sample["curve"]]
    report = Attribution(history, days, first, last, prior["capital"])
    tape = cross_execution.ArchivedTape(root, prior["start"], prior["end"])
    needed = cross_execution.needs(sample)
    tape.warm(needed)
    tape.warm_closes(needed, sample["decisions"])
    result = cross_execution.replay(SimpleNamespace(index=prior["indexCurve"]), sample, tape, prior["capital"], attribution=report)
    return dict(report.result(), reproduced={side: result[side]["net"] == prior[side]["net"]
                                             for side in ("strategy", "control")})
