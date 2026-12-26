"""Research-only 09:35 votes based on where the open falls within the first bar."""
from math import fsum, isfinite

import numpy as np

from finscope_market_data.overnight import opening_liquidity as liquidity
from finscope_market_data.overnight import opening_supported, opening_update
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'opening-location-v1'
LOOKBACK = 120
MIN_DAYS = 60
CONTROL = 'withoutLocationRise'
SELECTED = 'locationRise'
POSITION = 'positionRise'


def _features(day, bar):
    if not opening_update.usable(bar, day, opening_update.START):
        raise ValueError('Expected a usable first bar from the forecast session')
    return (2 * bar.open - bar.low - bar.high) / (bar.high - bar.low), bar.open == bar.low


def observation(day, first, last):
    """Missing exits must not change the cross-sectional features of a past opening."""
    point, floor = _features(day, first)
    outcome = None
    if opening_update.usable(last, day, opening_update.TARGET):
        outcome = (last.close > first.close) - (last.close < first.close)
    return point, floor, outcome


def _adjustment(history, current):
    features, targets = [], []
    for _, market in history:
        records = [market[c] for c in current if c in market]
        up = sum(label == 1 for _, _, label in records)
        down = sum(label == -1 for _, _, label in records)
        if up + down == 0 or sum(label is not None for _, _, label in records) < MIN_PEERS:
            continue
        # All opening bars enter the two averages. Only non-flat outcomes determine the target.
        features.append([sum(r[i] for r in records) / len(records) for i in (0, 1)])
        targets.append(up / (up + down) - .5)
    if len(targets) < MIN_DAYS:
        return len(targets), 0., 0.
    x, y = np.asarray(features), np.asarray(targets)
    mean, scale = x.mean(axis=0), x.std(axis=0).clip(1e-6)
    design = ((x - mean) / scale).clip(-3, 3)
    design -= design.mean(axis=0)
    # Independent ridge fits with one unit of penalty per date. No daily intercept in the vote.
    slopes = (design.T @ (y - y.mean())) / (len(y) + np.sum(design * design, axis=0))
    today = np.mean(list(current.values()), axis=0)
    delta = ((today - mean) / scale).clip(-3, 3) * slopes
    return len(targets), float(delta[0]), float(delta[1])


def choose(day, rows, first, history):
    """Use this group's quoted names on each earlier session. Keep the votes separate from probabilities."""
    dates = [d for d, _ in history]
    if len(dates) > LOOKBACK or dates != sorted(set(dates)) or (dates and dates[-1] >= day):
        raise ValueError('Invalid opening location training window')
    codes = [r['code'] for r in rows]
    if not rows or len(set(codes)) != len(rows) or not set(codes) <= first.keys():
        raise ValueError('Invalid opening location quote set')
    required = ('probability', 'activityShift', liquidity.SCORE)
    if (any(type(r.get(k)) not in (int, float) or not 0 <= r[k] <= 1 for r in rows for k in required)
            or any(type(r.get('ceiling')) is not bool for r in rows)):
        raise ValueError('Invalid opening location inputs')
    current = {c: _features(day, first[c]) for c in sorted(codes)}
    training, position, floor = _adjustment(history, current)
    field = liquidity.SCORE if any(r['probability'] > .5 for r in rows) else 'activityShift'

    def average(key):
        return fsum(r[key] for r in rows) / len(rows)

    anchor = (average('probability') + average('activityShift')) / 2
    center = average(field)
    for row in rows:
        if row['ceiling']:
            row[CONTROL] = row[SELECTED] = row[POSITION] = row['activityShift'] > .5
            continue
        adjusted = anchor + row[field] - center
        row[CONTROL] = adjusted > .5
        row[SELECTED] = adjusted + (position + floor) / 2 > .5
        row[POSITION] = row[field] + position > .5
    return dict(version=VERSION, begin=dates[0] if dates else None, end=dates[-1] if dates else None,
                training=training, position=position, floor=floor)


def compare(forecasts, target, *, include_primary=False):
    """One merged list per exchange session. Preserve decisions even for unpriced stocks."""
    dates = [f['day'] for f in forecasts]
    if not dates or dates != sorted(set(dates)):
        raise ValueError('Expected distinct ordered opening location sessions')
    rows = [r for f in forecasts for r in f['rows']]
    days = np.repeat(np.arange(len(dates)), [len(f['rows']) for f in forecasts])
    if any(not f['rows'] or len(f['rows']) != len({r['code'] for r in f['rows']}) for f in forecasts):
        raise ValueError('Empty or duplicate opening location list')
    if any(r[target] is not None and (type(r[target]) not in (float, int)
                                     or not isfinite(r[target]) or r[target] <= -1) for r in rows):
        raise ValueError('Invalid opening location outcome')
    actual = np.array([r[target] for r in rows], dtype=float)
    valid, up = ~np.isnan(actual), actual > 0
    counts = np.bincount(days, weights=valid)

    def votes(key):
        if any(type(r.get(key)) is not bool for r in rows):
            raise ValueError('Incomplete opening location vote')
        return np.array([r[key] for r in rows])

    def measure(calls):
        return dict(calls=int(calls.sum()), correct=int(((calls == up) & valid).sum()), hits=int((calls & up).sum()),
                    falseAlarms=int((calls & ~up & valid).sum()), missing=int((calls & ~valid).sum()))

    controls = dict(base=np.array([r['probability'] > .5 for r in rows]),
                    activity=np.array([r['activityShift'] > .5 for r in rows]),
                    allNonUp=np.zeros(len(rows), dtype=bool), allUp=np.ones(len(rows), dtype=bool),
                    supported=votes(opening_supported.SELECTED), withoutLocation=votes(CONTROL))
    if include_primary:
        controls.update(primary=np.array([r['primary'] > .5 for r in rows]), rotation=votes(liquidity.ROTATED))
    report = {key: measure(calls) for key, calls in controls.items()}
    for key, field in (('location', SELECTED), ('position', POSITION)):
        calls = votes(field)
        report[key] = measure(calls)
        for name, before in controls.items():
            report[key]['vs' + name[0].upper() + name[1:]] = liquidity.decision_change(
                before, calls, actual, days, counts)
    trained = sum(f['location']['training'] >= MIN_DAYS for f in forecasts)
    return dict(version=VERSION, days=len(dates), trainedDays=trained, quotes=len(rows),
                samples=int(valid.sum()), **report)
