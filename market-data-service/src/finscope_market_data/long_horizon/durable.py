"""Pre-registered profitable value test (803f7598). All inputs predate the monthly decision."""
from dataclasses import dataclass

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import archive, early_sources, earnings_industries, earnings_inputs, income_protocol, income_scores
from . import quality_scores, signals

VERSION = "durable-value-v1"
MAIN = "DURABLE"
BASE = income_protocol.PRIMARY
RULES = (MAIN, BASE, "ELIGIBLE", "VALUE", "QUALITY", "LATE", "UNBUFFERED", "NO_BANK", "BASE_NO_BANK")
SPANS = ("middle", "latest")
BANK = "C0701"


def load(root, parent):
    dates = earnings_inputs.dates(parent)
    groups, receipts = earnings_industries.load(root)
    values, manifests = {}, {}
    for day in dates[:-1]:
        if day < "2021-12":
            item = early_sources.read(root, "valuation", day)
            table = {k: (row[2], row[4]) for k, row in item["result"].items()}
        else:
            rows = archive.valuation_rows(root / archive.FOLDER / archive.DB_NAME, day)
            if not rows:
                raise ValueError(f"{day} 缺少历史估值表")
            table = {c: (pe, pb) for c, _, _, pe, pb in rows[0]}
        if len(table) < 3000:
            raise ValueError(f"{day} 估值截面不足三千只")
        values[day] = table
        manifests[day] = sealed.digest(table)
    return earnings_inputs.Inputs(dates, values, groups), sealed.digest([manifests, receipts])


def factors(codes, data, day, lag):
    if lag not in (1, 2):
        raise ValueError("仅允许登记的估值滞后月数")
    end = data.dates.index(day) - lag
    if end < 12:
        raise ValueError("持续盈利至少需要五个相隔三个月的截面")
    dates = data.dates[end-12:end+1:3]
    if [earnings_inputs.months_between(day, d) for d in dates] != list(range(lag+12, lag-1, -3)):
        raise ValueError("持续盈利估值月份错位")
    panels = [data.ratios[d] for d in dates]
    ratios = np.array([[p.get(c, (None, None)) for c in codes] for p in panels], dtype=float)
    eligible = (np.isfinite(ratios) & (ratios > 0)).all(axis=(0, 2))
    count = int(eligible.sum())
    if count < 100 or 2 * count < len(codes):
        raise ValueError(f"{day} 持续盈利合格池不足一百只或原池一半")
    pe, pb = ratios[:, eligible, :].transpose(2, 0, 1)
    value = 1 / pe[-1]
    quality = np.partition(pb / pe, 1, axis=0)[1]
    if not np.isfinite(value).all() or not np.isfinite(quality).all():
        raise ValueError("持续盈利分数无效")
    v, q = np.zeros((2, len(codes)))
    v[eligible], q[eligible] = signals.percentile(value), signals.percentile(quality)
    return v, q, frozenset(codes[eligible].tolist()), dict(dates=dates, eligible=count)


@dataclass(frozen=True)
class Section:
    original: quality_scores.Section
    scores: dict
    pools: dict
    sectors: dict
    audit: dict

    @property
    def prices(self):
        return self.original.prices

    def choose(self, rule, held):
        return signals.ranks(self.original.frame, self.scores[rule], held, eligible=self.pools.get(rule),
                             buffered=rule != "UNBUFFERED")


def section(original, data):
    codes, day = original.frame.codes, original.audit["day"]
    base = original.scores[BASE]
    v, q, valid, current = factors(codes, data, day, 1)
    lv, lq, delayed, late = factors(codes, data, day, 2)
    vintage = earnings_industries.as_of(day).cutoff
    sectors = data.industries[vintage]
    nonbank = frozenset(c for c in codes.tolist() if c in sectors and sectors[c] != BANK)
    main = (2 * base + v + q) / 4
    scores = {BASE: base, MAIN: main, "ELIGIBLE": base, "VALUE": (2 * base + v) / 3,
              "QUALITY": (2 * base + q) / 3, "LATE": (2 * base + lv + lq) / 4, "UNBUFFERED": main,
              "NO_BANK": main, "BASE_NO_BANK": base}
    pools = dict.fromkeys((MAIN, "ELIGIBLE", "VALUE", "QUALITY", "UNBUFFERED"), valid)
    pools.update(LATE=delayed, NO_BANK=valid & nonbank, BASE_NO_BANK=nonbank)
    proof = [original.audit["scoreDigest"], *[x.tolist() for x in (v, q, lv, lq)],
             sorted(valid), sorted(delayed), sorted(nonbank)]
    audit = dict(day=day, universe=len(codes), current=current, late=late, vintage=vintage,
                 stale=earnings_inputs.expired(day, vintage), scoreDigest=sealed.digest(proof))
    return Section(original, scores, pools, sectors, audit)


def frames(tape, history, name, data, expected):
    samples = income_scores.frames(tape, history, name)
    if [s.audit for s in samples.values()] != expected:
        raise ValueError("持续盈利研究基础股票池或原组合评分与冻结档不符")
    return {i: section(s, data) for i, s in samples.items()}
