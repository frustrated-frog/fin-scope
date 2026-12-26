"""Keep unscored names at their pre-buffer ranks. The cash veto only applies to scored companies."""
from collections import Counter

import numpy as np

from . import archive, quality_inputs, quality_scores, signals, starts
from .quality_scores import ORIGINAL, PRIMARY, Section

RULES = ("LOCK", "LOCK_NO_CASH", "CASH_VETO")
PAIRS = (("LOCK", PRIMARY), ("LOCK", ORIGINAL), ("LOCK", "512890"), ("LOCK", "LOCK_NO_CASH"),
         ("CASH_VETO", ORIGINAL), ("CASH_VETO", "512890"))


def order(codes, scores):
    return np.lexsort((codes, -scores))


def preserve(codes, original, candidate, valid):
    """Assign an unambiguous ordinal score even if several primary scores tie."""
    ranked = order(codes, original)
    replacement = order(codes, candidate)
    ranked[valid[ranked]] = replacement[valid[replacement]]
    weights = np.empty(len(ranked))
    weights[ranked] = np.arange(len(ranked), 0, -1)
    return weights


def select_pool(frame, actual, mask):
    # Both denominators are the same strictly positive TTM sales.
    keep = ~(mask & (actual[2] > 0) & (actual[3] <= 0))
    selected = signals.Sample(frame.codes[keep], frame.prices[keep], frame.returns[:, keep],
                              frame.amounts[:, keep], frame.average[keep])
    return selected, keep


def before_buffer(codes, scores, available):
    sorted_codes = codes[order(codes, scores)]
    return {label: sum(code not in available for code in sorted_codes[:stop])
            for label, stop in (("top20", signals.SLOTS), ("top40", signals.BUFFER))}


def section(tape, i, data, months, expected):
    day = tape.days[i]
    current = quality_scores.section(tape, i, data, months)
    if current.audit != expected:
        raise ValueError("原财务评分已变化，不能解释序位影响")
    frame = current.frame
    _, _, base = starts.monthly_scores(tape, i)
    original = base[ORIGINAL]
    metrics, valid, _ = quality_scores.components(frame.codes, day, data, months)
    screened, keep = select_pool(frame, metrics[0], valid)
    scores = {k: preserve(frame.codes, original, current.scores[source], valid)
              for k, source in (("LOCK", PRIMARY), ("LOCK_NO_CASH", "NO_CASH"))}
    scores["CASH_VETO"] = original[keep]
    pools = {"CASH_VETO": screened}
    counts = {key: before_buffer(pools.get(key, frame).codes, values, current.available)
              for key, values in {ORIGINAL: original, PRIMARY: current.scores[PRIMARY], **scores}.items()}
    if counts[ORIGINAL] != counts["LOCK"] or counts[ORIGINAL] != counts["LOCK_NO_CASH"]:
        raise ValueError("未评分股票的原始序位不一致")
    snapshot = {k: [pools.get(k, frame).codes.tolist(), s.tolist()] for k, s in scores.items()}
    audit = dict(day=day, raw=counts, vetoed=int((~keep).sum()), market60=current.audit["market60"],
                 scoreDigest=archive.fingerprint(archive.canonical(snapshot)))
    return Section(frame, current.prices, scores, current.available, audit, pools)


def frames(tape, data, initial):
    grid = quality_inputs.snapshot_dates(tape.days)
    return {tape.days.index(day): section(tape, tape.days.index(day), data, months, expected)
            for (day, months), expected in zip(grid.items(), initial, strict=True)}


def excluded_targets(samples, dates, paths, data):
    """Explain the primary and baseline missing seats from the same already dated inputs."""
    by_day = {sample.audit["day"]: sample.available for sample in samples.values()}
    counts = {}
    for key in (ORIGINAL, PRIMARY, *RULES):
        reasons = Counter()
        for row, day in zip(paths[key]["selections"], dates, strict=True):
            if row["day"] != day:
                raise ValueError("缺数归因与账户选股时间不符")
            for code in row["targets"]:
                if code not in by_day[day]:
                    values, reason = quality_scores.disclosed(data, code, day, quality_inputs.periods(day))
                    reasons["noEstimate" if values is not None else reason] += 1
        counts[key] = dict(reasons)
    return counts
