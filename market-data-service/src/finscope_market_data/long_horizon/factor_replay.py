"""Monthly scores on the unchanged dividend universe. Historical experiments only."""
from dataclasses import dataclass

from . import income_scores, quality_scores, signals


@dataclass(frozen=True)
class Section:
    original: quality_scores.Section
    scores: dict
    pools: dict
    audit: dict
    sectors: dict | None = None

    @property
    def prices(self):
        return self.original.prices

    def choose(self, rule, held):
        return signals.ranks(self.original.frame, self.scores[rule], held, eligible=self.pools.get(rule),
                             buffered=rule != "UNBUFFERED")


def frames(tape, series, name, expected, section, data):
    samples = income_scores.frames(tape, series, name)
    if [s.audit for s in samples.values()] != expected:
        raise ValueError("基础股票池或原组合评分与冻结档不符")
    return {i: section(s, data) for i, s in samples.items()}
