"""Calibrate non-rise risk from the first bar's price resolution and prior list breadth."""
from collections import defaultdict
from math import isclose
from statistics import fmean

from finscope_market_data.overnight import opening_update

VERSION = 'opening-flat-risk-v1'


def fit(sample, cohort_id):
    # The caller has already filtered and deduplicated the original-list observations.
    moves = defaultdict(list)
    for session, _, _, move in sample:
        moves[session].append(move)
    return {'version': VERSION, 'cohortId': cohort_id, 'days': len(moves),
            'upRate': fmean(fmean(v > 0 for v in batch) for batch in moves.values()),
            'flatRate': fmean(fmean(v == 0 for v in batch) for batch in moves.values())}


def valid(model, cohort):
    return (isinstance(model, dict) and model.get('version') == VERSION
            and model.get('cohortId') == cohort['trainingId'] and model.get('days') == cohort['days']
            and all(type(model.get(k)) in (int, float) and 0 <= model[k] < 1 for k in ('upRate', 'flatRate'))
            and model['upRate'] + model['flatRate'] <= 1 + 1.e-12)


def flat_risk(model, bar):
    if model['days'] < opening_update.CALIBRATION_DAYS or model['upRate'] > .5:
        return None
    return price_mass(bar)


def price_ticks(bar):
    # Only raw share prices on the one-cent grid. Never round adjusted prices onto it.
    for price in (bar.open, bar.high, bar.low, bar.close):
        if not isclose(price * 100, round(price * 100), rel_tol=0., abs_tol=1.e-7):
            return None
    ticks = round((bar.high - bar.low) * 100)
    return ticks if ticks > 0 else None


def price_mass(bar):
    ticks = price_ticks(bar)
    return 1 / (2 * ticks + 1) if ticks else None


def predict(model, bar, previous):
    risk = flat_risk(model, bar)
    if risk is None or risk <= model['flatRate']:
        return previous
    # The old probability already includes the cohort's ordinary share of flat exits.
    return previous * (1 - risk) / (1 - model['flatRate'])


def same_count_correct(pairs):
    """Retrospective control on paired rows. Rank without labels and break ties by code."""
    rows = sorted(pairs, key=lambda row: (-row[1], row[0]))
    count = sum(new > .5 for _, _, new, _ in rows)
    return sum((i < count) == up for i, (_, _, _, up) in enumerate(rows))
