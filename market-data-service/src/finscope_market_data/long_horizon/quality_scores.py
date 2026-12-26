"""Five fixed contrasts for the 2026-12-27 quality-growth study. No forward account state."""
from collections import Counter
from dataclasses import dataclass
from math import isfinite

import numpy as np

from . import archive, quality_inputs, signals, starts

PRIMARY = "REPORT"
RULES = (PRIMARY, "NO_CASH", "DIRECT", "RECENT", "LAGGED")
ORIGINAL = "EP_ONLY"
FUND = "512890"


@dataclass(frozen=True)
class Section:
    frame: signals.Sample
    prices: dict
    scores: dict
    available: frozenset
    audit: dict
    pools: dict | None = None

    def choose(self, key, held):
        frame = self.pools[key] if self.pools and key in self.pools else self.frame
        return signals.ranks(frame, self.scores[key], held)


def factors(sales, profit, cash, prior_sales, prior_profit):
    if sales <= 0 or prior_sales <= 0:
        return None
    raw = (sales / prior_sales - 1, (profit - prior_profit) / prior_sales, profit / sales, cash / sales)
    return raw if all(isfinite(value) for value in raw) else None


def disclosed(data, code, signal, periods):
    latest = ""
    lines = []
    for kind, series in (("income", periods), ("cash", periods[:3])):
        for period in series:
            row = data[kind, period].get(code)
            if not row:
                return None, "noReport"
            notice, update, scope, *amounts = row
            # A later revision cannot fill a gap. A date-only stamp is available after that close.
            if not notice or not update or notice <= period:
                return None, "noDate"
            if max(notice, update) >= signal:
                return None, "later"
            if scope != "通用":
                return None, "scope"
            if None in amounts:
                return None, "noAmount"
            latest = max(latest, notice, update)
            lines.append(amounts)
    sales, profit = zip(*lines[:5], strict=True)
    cash = [v[0] for v in lines[5:]]
    values = factors(sales[0] + sales[1] - sales[2], profit[0] + profit[1] - profit[2],
                     cash[0] + cash[1] - cash[2], sales[2] + sales[3] - sales[4],
                     profit[2] + profit[3] - profit[4])
    return (values, latest) if values is not None else (None, "invalidSales")


def estimates(data, code, current, previous):
    row = data["ratios", current].get(code)
    prior = data["ratios", previous].get(code)
    if not row or not prior:
        return None
    cap, ps, pe, pcf = row
    old_cap, old_ps, old_pe, _ = prior
    if (not pe or not pcf or not old_pe or any(v is None or v <= 0 for v in (cap, ps, old_cap, old_ps))):
        return None
    return factors(cap / ps, cap / pe, cap / pcf, old_cap / old_ps, old_cap / old_pe)


def components(codes, signal, data, months):
    """Hold the sample constant across the no-cash, valuation and vintage contrasts."""
    if not months[3] < months[1] < months[2] < months[0] < signal:
        raise ValueError("质量成长历史估值错位")
    periods = quality_inputs.periods(signal)
    metrics = np.full((3, 4, len(codes)), np.nan)
    excluded = Counter()
    latest = ""
    for i, code in enumerate(codes):
        actual, stamp = disclosed(data, code, signal, periods)
        if actual is None:
            excluded[stamp] += 1
            continue
        recent = estimates(data, code, *months[:2])
        lagged = estimates(data, code, *months[2:])
        if recent is None or lagged is None:
            excluded["noEstimate"] += 1
            continue
        metrics[:, :, i] = actual, recent, lagged
        latest = max(latest, stamp)
    mask = np.isfinite(metrics).all(axis=(0, 1))
    count = int(mask.sum())
    if count + sum(excluded.values()) != len(codes):
        raise ValueError("质量成长有效样本与缺失原因不平")
    audit = dict(day=signal, period=periods[0], months=list(months), latest=latest or None,
                 eligible=len(codes), matched=count, reasons=dict(excluded),
                 sufficient=count >= 100 and count * 2 >= len(codes))
    return metrics, mask, audit


def combine(metrics, base):
    actual, recent, lagged = (np.array([signals.percentile(line) for line in group]) for group in metrics)
    report = actual.mean(axis=0)
    original = base[ORIGINAL]
    return dict(REPORT=(2 * original + report) / 3, NO_CASH=(2 * original + actual[:3].mean(axis=0)) / 3,
                DIRECT=(base["L1"] + report) / 2, RECENT=(2 * original + recent.mean(axis=0)) / 3,
                LAGGED=(2 * original + lagged.mean(axis=0)) / 3)


def section(tape, i, data, months):
    frame, prices, base = starts.monthly_scores(tape, i)
    day = tape.days[i]
    raw, mask, audit = components(frame.codes, day, data, months)
    scores = combine(raw, base)
    audit["market60"] = float(tape.index[i] / tape.index[i-60] - 1)
    audit["scoreDigest"] = archive.fingerprint(archive.canonical(dict(
        codes=frame.codes.tolist(), valid=mask.tolist(), scores={key: v.tolist() for key, v in scores.items()})))
    return Section(frame, prices, scores, frozenset(frame.codes[mask].tolist()), audit)


def frames(tape, data):
    grid = quality_inputs.snapshot_dates(tape.days)
    return {tape.days.index(day): section(tape, tape.days.index(day), data, months)
            for day, months in grid.items()}
