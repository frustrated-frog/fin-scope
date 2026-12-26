"""Reassign the base 09:35 rise calls using liquidity and opening activity, before settlement."""
from collections import defaultdict
from math import exp, isfinite, log, sqrt

import numpy as np

from finscope_market_data.overnight import opening_activity_shift, opening_ceiling, opening_flat, opening_quota

VERSION = 'opening-liquidity-order-v1'
SCORE = 'liquidityScore'
SELECTED = 'liquiditySelected'
CONTROL = 'activityAtBaseQuota'


def _clip(value):
    return min(1.5, max(-1.5, value))


def score(previous, bar, shape, reference, close, limits):
    """A sorting key only. No threshold or direct probability interpretation."""
    ticks = opening_flat.price_ticks(bar)
    if (not ticks or opening_ceiling.at_ceiling(limits, bar)
            or type(shape) not in (float, int) or not isfinite(shape)
            or not isinstance(reference, (tuple, list)) or len(reference) != 3):
        return previous
    _, width, amount = reference
    if not all(type(x) in (float, int) and isfinite(x) and x > 0 for x in (width, amount, close, bar.amount)):
        return previous
    # Smooth today's price resolution with the stock's usual first-bar range in cents.
    typical = max(1., 100 * bar.close * width)
    flat = 1 / (1 + 2 * sqrt(ticks * typical))
    flow = _clip(log(bar.amount / amount))
    spread = _clip(log((bar.high - bar.low) / bar.open / width))
    surprise = (_clip(.15 - _clip(flow * spread)) + .5 - abs(flow)) / 2
    weight = sqrt(min(1., bar.amount / opening_activity_shift.FULL_AMOUNT))
    advance = min(1.5, max(0., (bar.close / close - 1) / .04))
    signal = surprise + .5 * min(1., max(-1., shape)) - weight * advance
    alternative = (1 - flat) / (1 + exp(-.1 * signal))
    return previous + weight * (alternative - previous)


def rank(rows, *, base='probability', activity='activityShift'):
    """Keep every name including unpriced exits. Boundary ties revert to the original calls."""
    original = {r['code'] for r in rows if r[base] > .5}
    if len({r['code'] for r in rows}) != len(rows):
        raise ValueError('Duplicate opening quote in liquidity order')
    selections = {}
    for field, selected in ((activity, CONTROL), (SCORE, SELECTED)):
        reservation = opening_quota.reserve(rows, base, field)
        if reservation == 'incomplete':
            raise ValueError('Incomplete liquidity order')
        tied = reservation == 'tied'
        selections[selected] = (original if tied else reservation[1], tied)
    for row in rows:
        for selected, (codes, tied) in selections.items():
            row[selected] = row['code'] in codes
            if tied:
                row[selected + 'Tie'] = True
            else:
                row.pop(selected + 'Tie', None)


def _difference(before, after, actual, days, counts, slots):
    changed = before != after
    added = changed & after & np.isnan(actual)
    removed = changed & before & np.isnan(actual)
    unknown = int(added.sum() + removed.sum())
    up = actual > 0
    hit = np.bincount(days, weights=np.where(up, after.astype(int) - before, 0))
    delta = np.bincount(days, weights=np.where(np.isnan(actual), 0, (after == up).astype(int) - (before == up)))
    gain, confirmed = int(delta.sum()), int(hit.sum())
    result = dict(replaced=int((changed & after).sum()), gain=gain, confirmedGain=confirmed,
                  minGain=confirmed - int(removed.sum()), maxGain=confirmed + int(added.sum()),
                  minCorrectGain=gain - unknown, maxCorrectGain=gain + unknown,
                  wins=int((delta > 0).sum()), losses=int((delta < 0).sum()),
                  gainWithoutBest=gain - int(delta.max()) if len(delta) > 1 else None)
    # Keep independent lists on the same day together, including zero and full quotas.
    n = len(delta)
    if n >= 20:
        starts = np.random.default_rng(2026).integers(n, size=(10_000, (n + 4) // 5))
        draws = ((starts[:, :, None] + np.arange(5)) % n).reshape(len(starts), -1)[:, :n]
        for name, change, size in (('direction', delta, counts), ('quota', hit, slots)):
            den = size[draws].sum(axis=1)
            valid = den > 0
            if valid.any():
                rates = change[draws].sum(axis=1)[valid] / den[valid]
                result[name + 'Interval95'] = np.quantile(rates, [.025, .975]).tolist()
    return result


def compare(batches, *, target, base='probability'):
    """Score the two fixed rankings against exactly the same reserved base slots."""
    by_day = defaultdict(dict)
    ties = control_ties = 0
    for day, rows in batches:
        if not rows:
            continue
        ties += bool(rows[0].get(SELECTED + 'Tie'))
        control_ties += bool(rows[0].get(CONTROL + 'Tie'))
        calls = sum(r[base] > .5 for r in rows)
        for field in (CONTROL, SELECTED):
            if any(type(r.get(field)) is not bool for r in rows) or sum(r[field] for r in rows) != calls:
                raise ValueError('Opening call count changed')
        for row in rows:
            actual = row.get(target)
            if actual is not None and (type(actual) not in (int, float) or not isfinite(actual) or actual <= -1):
                raise ValueError('Invalid opening outcome')
            if row['code'] in by_day[day]:
                raise ValueError('Duplicate opening quote in liquidity comparison')
            by_day[day][row['code']] = row
    if not by_day:
        return None
    dates = sorted(by_day)
    data = [r for d in dates for r in by_day[d].values()]
    days = np.repeat(np.arange(len(dates)), [len(by_day[d]) for d in dates])
    actual = np.array([r.get(target) for r in data], dtype=float)
    valid = ~np.isnan(actual)
    original = np.array([r[base] > .5 for r in data])
    control = np.array([r[CONTROL] for r in data])
    trial = np.array([r[SELECTED] for r in data])
    counts = np.bincount(days, weights=valid)
    slots = np.bincount(days, weights=original)

    def measure(selected):
        return dict(correct=int(((selected == (actual > 0)) & valid).sum()), hits=int((selected & (actual > 0)).sum()),
                    falseAlarms=int((selected & (actual <= 0)).sum()), missing=int((selected & ~valid).sum()))

    return dict(version=VERSION, days=len(dates), quotes=len(data), samples=int(valid.sum()),
                slots=int(original.sum()), tied=ties, activityTied=control_ties,
                base=measure(original), activity=measure(control), trial=measure(trial),
                vsBase=_difference(original, trial, actual, days, counts, slots),
                vsActivity=_difference(control, trial, actual, days, counts, slots))
