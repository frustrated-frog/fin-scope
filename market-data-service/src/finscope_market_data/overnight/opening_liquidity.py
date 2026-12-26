"""Reassign the base 09:35 rise calls using liquidity and opening activity, before settlement."""
from collections import defaultdict
from math import exp, isfinite, log, sqrt

import numpy as np

from finscope_market_data.overnight import opening_activity_shift, opening_ceiling, opening_direction
from finscope_market_data.overnight import opening_flat, opening_quota

VERSION = 'opening-liquidity-order-v1'
ACTIVITY_VERSION = 'opening-activity-quota-v1'
SCORE = 'liquidityScore'
SELECTED = 'liquiditySelected'
CONTROL = 'activityAtBaseQuota'
ROTATED = 'rotationSelected'
UNRESTRICTED = 'liquidityAtActivityQuota'
DECISIONS = (ROTATED, UNRESTRICTED, ROTATED + 'Tie', 'baseUnanimous')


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


def _original(rows, base):
    if len({r['code'] for r in rows}) != len(rows):
        raise ValueError('Duplicate opening quote in liquidity order')
    if any(type(r.get(base)) not in (int, float) or not 0 <= r[base] <= 1 for r in rows):
        raise ValueError('Invalid base opening direction')
    return {r['code'] for r in rows if r[base] > .5}


def rank(rows, *, base='probability', activity='activityShift'):
    """Keep every name including unpriced exits. Boundary ties revert to the original calls."""
    original = _original(rows, base)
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


def rank_activity(rows, *, base='probability', activity='activityShift'):
    """Use activity calls as the budget. A one-sided base cannot support a reranking."""
    base_calls = _original(rows, base)
    unanimous = len(base_calls) in (0, len(rows))
    chosen = opening_quota.reserve(rows, activity, SCORE)
    if chosen == 'incomplete':
        raise ValueError('Incomplete activity quota')
    tied = chosen == 'tied'
    if tied:
        before = after = {r['code'] for r in rows if r[activity] > .5}
    else:
        before, after = chosen
    for row in rows:
        row[UNRESTRICTED] = row['code'] in after
        row[ROTATED] = row['code'] in (before if unanimous else after)
        row['baseUnanimous'] = unanimous
        row[ROTATED + 'Tie'] = tied


def pooled(groups, quotes):
    """One decision per security and fee, made solely from the plan and its verified first bars."""
    names = defaultdict(set)
    for group in groups.values():
        for member in group['rows']:
            if member['code'] in quotes:
                names[group['costBps']].add(member['code'])
    orders = {}
    required = (SCORE, opening_activity_shift.FIELD, opening_direction.BASE)
    for fee, codes in names.items():
        # A legacy or incomplete set cannot be promoted to a frozen comparison.
        if any(any(field not in quotes[c] for field in required) for c in codes):
            continue
        rows = [{'code': c, **{k: quotes[c][k] for k in required}} for c in sorted(codes)]
        rank_activity(rows, base=opening_direction.BASE, activity=opening_activity_shift.FIELD)
        orders[fee] = {r['code']: r for r in rows}
    return orders


def decision_change(before, after, actual, days, counts, slots=None):
    """Keep missing outcomes paired, whether or not the two decisions share a fixed budget."""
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
    if slots is None:
        result['added'] = result.pop('replaced')
        result['removed'] = int((changed & before).sum())
    # Keep independent lists on the same day together, including zero and full quotas.
    n = len(delta)
    if n >= 20:
        starts = np.random.default_rng(2026).integers(n, size=(10_000, (n + 4) // 5))
        draws = ((starts[:, :, None] + np.arange(5)) % n).reshape(len(starts), -1)[:, :n]
        for name, change, size in (('direction', delta, counts), ('quota', hit, slots)):
            if size is None:
                continue
            den = size[draws].sum(axis=1)
            valid = den > 0
            if valid.any():
                rates = change[draws].sum(axis=1)[valid] / den[valid]
                result[name + 'Interval95'] = np.quantile(rates, [.025, .975]).tolist()
    return result


def _paired(batches, target, base, control_field, trial_field):
    by_day = defaultdict(dict)
    ties = control_ties = unanimous = 0
    for day, rows in batches:
        if not rows:
            continue
        ties += bool(rows[0].get(trial_field + 'Tie'))
        control_ties += bool(rows[0].get(control_field + 'Tie'))
        unanimous += bool(rows[0].get('baseUnanimous'))
        calls = sum(r[base] > .5 for r in rows)
        for field in (control_field, trial_field):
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
    control = np.array([r[control_field] for r in data])
    trial = np.array([r[trial_field] for r in data])
    counts = np.bincount(days, weights=valid)
    slots = np.bincount(days, weights=original)

    def measure(selected):
        return dict(correct=int(((selected == (actual > 0)) & valid).sum()), hits=int((selected & (actual > 0)).sum()),
                    falseAlarms=int((selected & (actual <= 0)).sum()), missing=int((selected & ~valid).sum()))

    common = dict(days=len(dates), quotes=len(data), samples=int(valid.sum()), slots=int(original.sum()), tied=ties)
    prior = decision_change(original, trial, actual, days, counts, slots)
    alternative = decision_change(control, trial, actual, days, counts, slots)
    if trial_field == ROTATED:
        return dict(version=ACTIVITY_VERSION, **common, unanimousLists=unanimous,
                    activity=measure(original), unrestricted=measure(control), trial=measure(trial),
                    vsActivity=prior, vsUnrestricted=alternative)
    return dict(version=VERSION, **common, activityTied=control_ties, base=measure(original),
                activity=measure(control), trial=measure(trial), vsBase=prior, vsActivity=alternative)


def compare(batches, *, target, base='probability'):
    """Score the two fixed rankings against exactly the same reserved base slots."""
    return _paired(batches, target, base, CONTROL, SELECTED)


def compare_activity(batches, *, target, activity='activityShift'):
    """Pair the conditional reranking with the original and always-reranked activity quota."""
    return _paired(batches, target, activity, UNRESTRICTED, ROTATED)


def compare_frozen(batches, *, target, primary='primary', activity='activityShift'):
    """Older days can have all probabilities but no sealed ordering. Compare on complete lists only."""
    closed = [(d, rows) for d, rows in batches if any(ROTATED in r for r in rows)]
    if not closed:
        return None
    result = compare_activity(closed, target=target, activity=activity)
    rows = [r for _, batch in closed for r in batch]
    scored = [r for r in rows if r.get(target) is not None]
    up = sum(r[target] > 0 for r in scored)
    slots = sum(r[primary] > .5 for r in rows)
    hits = sum(r[primary] > .5 and r[target] > 0 for r in scored)
    errors = sum(r[primary] > .5 and r[target] <= 0 for r in scored)
    base = dict(slots=slots, hits=hits, falseAlarms=errors, missing=slots - hits - errors,
                correct=hits + len(scored) - up - errors)
    return dict(result, primary=base, allUp=up, allNonUp=len(scored) - up)
