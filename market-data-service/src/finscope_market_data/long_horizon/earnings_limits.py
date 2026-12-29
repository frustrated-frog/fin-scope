"""Paired, post-hoc restrictions in 9b46e61c. Always score the original population first."""
from collections import Counter
from dataclasses import dataclass

from ..paper import cross_experiment_archive as sealed
from . import earnings_archive as archive, earnings_audit, earnings_signals as model, earnings_study as study
from . import constrained, quality_scores, replay, signals

VERSION = "matched-limits-v1"
B, D = model.BASE, model.PRIMARY
CAP = 3
ARMS = ((B, D), ("B_CAP", "D_CAP"), ("B_RISE", "D_RISE"), ("B_BOTH", "D_BOTH"))
RULES = tuple(key for row in ARMS for key in row)
POLICY = {key: (ARMS[0][column], i in (1, 3), i in (2, 3))
          for i, pair in enumerate(ARMS) for column, key in enumerate(pair)}
PAIRS = tuple(pair for b, d in ARMS[1:] for pair in ((d, b), (d, D), (b, B)))
PATHS = len(RULES) * len(replay.CASES)


def folder(root):
    return archive.folder(root) / VERSION


def identity(report):
    settings = dict(policy=POLICY, cap=CAP, cases=replay.CASES, comparisons=PAIRS, slots=signals.SLOTS,
                    buffer=signals.BUFFER)
    return dict(version=VERSION, plan="9b46e61c", study=report["digest"], config=sealed.digest(settings))


@dataclass(frozen=True)
class Restricted:
    original: quality_scores.Section
    groups: tuple
    rising: frozenset
    audit: dict

    @property
    def prices(self):
        return self.original.prices

    def choose(self, rule, held):
        base, capped, profitable = POLICY[rule]
        return constrained.ranks(self.original.frame, self.original.scores[base], held,
                                 eligible=self.rising if profitable else None,
                                 group_limit=(self.groups, CAP) if capped else None)

    def describe(self, targets, rule):
        _, capped, profitable = POLICY[rule]
        if len(set(targets)) != len(targets) or not set(targets) <= self.prices.keys():
            raise ValueError("行业限制账户有重复目标或池外证券")
        lookup = dict(zip(self.original.frame.codes, self.groups, strict=True))
        counts = Counter(lookup[code] for code in targets)
        qualified = len(self.rising.intersection(targets))
        largest = max(counts.values(), default=0)
        if ((capped and largest > CAP) or (profitable and qualified != len(targets))
                or len(targets) > signals.SLOTS):
            raise ValueError("目标未遵守行业上限或盈利条件")
        return dict(size=len(targets), rising=qualified, missing=counts[None], largest=largest,
                    identified=max((v for k, v in counts.items() if k), default=0))


def restrict(sample, data):
    current = sample.audit["current"]
    tables = [data.ratios[day] for day in current["dates"]]
    mapping = data.industries[current["vintage"]]
    codes = sample.frame.codes.tolist()
    groups = tuple(mapping.get(c) for c in codes)
    rising = []
    for code in codes:
        _, growth, level = earnings_audit.changes(code, tables)
        if level is not None and level > 0 and growth > 0:
            rising.append(code)
    fingerprint = sealed.digest(dict(original=sample.audit["digest"], groups=groups, rising=rising))
    audit = dict(day=sample.audit["day"], eligible=len(rising), digest=fingerprint)
    return Restricted(sample, groups, frozenset(rising), audit)


def frames(tape, history, name, data, source, locked):
    originals = study.frames(tape, history, name, data, source)
    if [s.audit for s in originals.values()] != locked:
        raise ValueError("行业限制前的十组分数或原始输入已变化")
    return {i: restrict(sample, data) for i, sample in originals.items()}
