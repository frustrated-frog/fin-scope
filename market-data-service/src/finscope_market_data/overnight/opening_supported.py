"""Research-only direction decisions. The liquidity score supplies a vote, never a probability."""
from collections import defaultdict
from math import isfinite

import numpy as np

from finscope_market_data.overnight import opening_liquidity as liquidity
from finscope_market_data.overnight import opening_quota

VERSION = 'opening-supported-direction-v1'
SELECTED = 'supportedRise'
BASE_CONTROL = 'baseAtSupportedCount'
ACTIVITY_CONTROL = 'activityAtSupportedCount'


def choose(rows):
    """Reserve all decisions and controls from the first bars, including stocks without an exit."""
    if len({r['code'] for r in rows}) != len(rows):
        raise ValueError('Duplicate supported direction quote')
    fields = ('probability', 'activityShift', liquidity.SCORE)
    if any(type(r.get(k)) not in (int, float) or not 0 <= r[k] <= 1 for r in rows for k in fields):
        raise ValueError('Invalid supported direction input')
    supported = any(r['probability'] > .5 for r in rows)
    field = liquidity.SCORE if supported else 'activityShift'
    base = opening_quota.reserve(rows, field, 'probability')
    activity = opening_quota.reserve(rows, field, 'activityShift')
    tied = base == 'tied' or activity == 'tied'
    for row in rows:
        row[SELECTED] = row[field] > .5
        # The two same-count comparisons must cover exactly the same list.
        row[BASE_CONTROL] = None if tied else row['code'] in base[1]
        row[ACTIVITY_CONTROL] = None if tied else row['code'] in activity[1]


def _summary(batches, target, *, matched):
    by_day = defaultdict(dict)
    for day, rows in batches:
        for r in rows:
            value = r.get(target)
            if value is not None and (type(value) not in (float, int) or not isfinite(value) or value <= -1):
                raise ValueError('Invalid supported direction outcome')
            if r['code'] in by_day[day]:
                raise ValueError('Repeated supported direction outcome')
            by_day[day][r['code']] = r
    if not by_day:
        return None
    dates = sorted(by_day)
    rows = [r for d in dates for r in by_day[d].values()]
    days = np.repeat(np.arange(len(dates)), [len(by_day[d]) for d in dates])
    actual = np.array([r.get(target) for r in rows], dtype=float)
    up, valid = actual > 0, ~np.isnan(actual)
    counts = np.bincount(days, weights=valid)
    chosen = np.array([r[SELECTED] for r in rows])

    def measure(calls):
        return dict(calls=int(calls.sum()), correct=int(((calls == up) & valid).sum()), hits=int((calls & up).sum()),
                    falseAlarms=int((calls & ~up & valid).sum()), missing=int((calls & ~valid).sum()))

    if matched:
        slots = np.bincount(days, weights=chosen)
        controls = {'base': [r[BASE_CONTROL] for r in rows], 'activity': [r[ACTIVITY_CONTROL] for r in rows]}
    else:
        slots = None
        controls = {'base': [r['probability'] > .5 for r in rows], 'activity': [r['activityShift'] > .5 for r in rows],
                    'rotation': [r[liquidity.ROTATED] for r in rows], 'scoreOnly': [r[liquidity.SCORE] > .5 for r in rows],
                    'allNonUp': np.zeros(len(rows), dtype=bool), 'allUp': np.ones(len(rows), dtype=bool)}
    result = dict(days=len(dates), quotes=len(rows), samples=int(valid.sum()), trial=measure(chosen))
    for key, control in controls.items():
        calls = np.asarray(control)
        result[key] = measure(calls)
        diff = liquidity.decision_change(calls, chosen, actual, days, counts, slots)
        result['vs' + key[0].upper() + key[1:]] = diff
    return result


def compare(batches, *, target):
    """Never exclude a tied list from the full direction score or fill a missing slot."""
    batches = [(d, rows) for d, rows in batches if rows]
    matched = []
    fallback = 0
    for day, rows in batches:
        if any(type(r.get(k)) is not bool for r in rows for k in (SELECTED, liquidity.ROTATED)):
            raise ValueError('Incomplete supported direction')
        fallback += not any(r['probability'] > .5 for r in rows)
        controls = (BASE_CONTROL, ACTIVITY_CONTROL)
        if all(r[k] is None for r in rows for k in controls):
            continue
        count = sum(r[SELECTED] for r in rows)
        if any(any(type(r[k]) is not bool for r in rows) or sum(r[k] for r in rows) != count for k in controls):
            raise ValueError('Inconsistent supported direction count')
        matched.append((day, rows))
    result = _summary(batches, target, matched=False)
    if result:
        result.update(version=VERSION, fallbackLists=fallback, tiedLists=len(batches) - len(matched),
                      matched=_summary(matched, target, matched=True))
    return result
