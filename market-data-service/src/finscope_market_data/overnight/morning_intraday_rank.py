"""Research only. Reorder the middle of a merged tail list without changing its call count."""
from statistics import fmean

import numpy as np
from scipy.stats import rankdata

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.direction_dataset import FEATURES

VERSION = 'overnight-morning-intraday-rank-v1'
SESSIONS, MIN_OBSERVATIONS = 60, 30
LIMIT, PROTECTED = .05, 3
INTRADAY = FEATURES.index('MEAN_INTRADAY_5')
OVERNIGHT = FEATURES.index('MEAN_OVERNIGHT_5')


def profile(features, moves):
    """The last observation is the signal day's own morning, already known by both cutoffs."""
    history = np.asarray(moves, dtype=float)
    if history.shape != (SESSIONS,) or np.isinf(history).any():
        raise ValueError('Expected sixty exchange sessions with missing prices left in place')
    observed = history[np.isfinite(history)]
    if len(observed) < MIN_OBSERVATIONS:
        return None
    balance = float(features[INTRADAY]) - float(features[OVERNIGHT])
    if not np.isfinite(balance):
        raise ValueError('Invalid intraday or overnight return')
    return balance, fmean(np.clip(observed, -LIMIT, LIMIT))


def _middle(probabilities, profiles):
    ordered = sorted(probabilities.values())
    if len(ordered) < 2 * PROTECTED + 2:
        return []
    low, high = ordered[PROTECTED - 1], ordered[-PROTECTED]
    return [c for c, p in probabilities.items() if low < p < high and profiles[c] is not None]


def redistribute(probabilities, profiles):
    """Preserve both extremes including ties, missing inputs and the entire probability multiset."""
    if probabilities.keys() != profiles.keys() or any(
            number(p) is None or not 0 <= p <= 1 for p in probabilities.values()):
        raise ValueError('Expected one probability and one history per issued stock')
    result = probabilities.copy()
    middle = _middle(probabilities, profiles)
    slots = sorted(probabilities[c] for c in middle)
    if not slots or not slots[0] <= .5 < slots[-1]:
        return result
    # Rank against the whole available list. No settlement or choice of stock code breaks ties.
    codes = [c for c, pair in profiles.items() if pair is not None]
    data = np.asarray([profiles[c] for c in codes], dtype=float)
    if data.shape != (len(codes), 2) or not np.isfinite(data).all():
        raise ValueError('Invalid morning ranking inputs')
    scores = dict(zip(codes, rankdata(data, axis=0, method='average').sum(axis=1), strict=True))

    def priority(code):
        return scores[code], probabilities[code]

    order = sorted(middle, key=priority)
    for i, code in enumerate(order):
        if i and priority(order[i - 1]) == priority(code) and slots[i - 1] != slots[i]:
            return probabilities.copy()
        result[code] = slots[i]
    return result
