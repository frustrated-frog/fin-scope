"""Calibrate the average next-morning direction separately from the spread inside a list."""
from collections import Counter
from math import isclose
from statistics import fmean

import numpy as np

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import continuation, morning_move, morning_pool
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'overnight-morning-level-trial-v1'


def _slope(values, up):
    # Each pair is one calibration day, so a longer list has no extra influence.
    delta = values - .5
    denominator = delta @ delta + len(delta) * morning_move.PRIOR_SPREAD ** 2
    return float(np.clip(delta @ (up - .5) / denominator, 0., 1.))


def fit(model, data, before):
    """Use exactly the incumbent's disjoint calibration dates, including its maturity and size checks."""
    audit = model['audit']
    days, exits, features, moves = data
    counts = Counter(days[exits < before])
    dates = sorted(d for d, count in counts.items() if count >= continuation.MIN_PEERS)
    dates = dates[-continuation.CALIBRATION_DAYS:]
    if (len(dates) != continuation.CALIBRATION_DAYS or dates[0] != audit['calibrationStart']
            or audit['trainingThrough'] >= dates[0] or audit['calibrationDays'] != len(dates)):
        raise ValueError('Incompatible morning calibration dates')
    take = (exits < before) & np.isin(days, dates)
    if (np.any(days[take] >= exits[take]) or max(exits[take]) != audit['calibrationThrough']
            or not np.isfinite(moves[take]).all()):
        raise ValueError('Incompatible morning calibration outcomes')
    x = continuation.scale(features[take], model)
    scores = model['direction'].predict_proba(x)[:, 1]
    if not np.isfinite(scores).all() or np.any((scores < 0.) | (scores > 1.)):
        raise ValueError('Invalid raw morning forecast')
    group = np.searchsorted(dates, days[take])
    sizes = np.bincount(group)
    means = np.bincount(group, weights=scores) / sizes
    up = np.bincount(group, weights=moves[take] > 0.) / sizes
    return _slope(means, up)


def probabilities(raw, issued, slope, level):
    """Change only the common component. The stock-specific term retains the original shrinkage."""
    if (not raw or len(raw) != len(issued)
            or any(number(v) is None or not 0 <= v <= 1 for v in [slope, level, *raw])):
        raise ValueError('Invalid morning level inputs')
    pool = morning_pool.probabilities(issued)
    for value, original in zip(raw, issued, strict=True):
        rebuilt = .5 + slope * (value - .5)
        if not isclose(rebuilt, original, abs_tol=1.e-12, rel_tol=0.) or (rebuilt > .5) != (original > .5):
            raise ValueError('Cannot reproduce issued morning forecast')
    if len(raw) < MIN_PEERS:
        return pool
    # Average the two estimated slopes on the common displacement. Use the raw probabilities
    # directly: when the original slope is zero, the published values cannot be inverted.
    shift = (fmean(raw) - .5) * (level - slope) / 2
    return [min(1., max(0., p + shift)) for p in pool]
