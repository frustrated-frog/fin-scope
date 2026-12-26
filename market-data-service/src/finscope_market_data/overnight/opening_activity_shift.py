"""Conditional opening-direction trial based on the 09:35 bar and past opening activity."""
from math import exp, isfinite, log, sqrt

from finscope_market_data.overnight import opening_ceiling, opening_flat

VERSION = 'opening-activity-shift-v1'
FIELD = 'activityShiftProbability'
MAX_SCORE = 1.5
SCALE = .06
FULL_AMOUNT = 100_000_000.


def _excess(value, median):
    if value <= median:
        return 0.
    return min(MAX_SCORE, log(value / median))


def predict(previous, bar, score, reference, limits):
    """Adjust the flat-aware odds only where the shape and first-bar evidence agree."""
    if (type(score) not in (float, int) or not isfinite(score) or bar.amount <= 0
            or not isinstance(reference, (tuple, list)) or len(reference) != 3
            or opening_flat.price_mass(bar) is None or opening_ceiling.at_ceiling(limits, bar)):
        return previous
    _, width, amount = reference
    if not all(type(v) in (float, int) and isfinite(v) and v > 0 for v in (width, amount)):
        return previous
    if score >= 1:
        # The mean of three standardized shape components must clear one standard unit.
        # Downweight light trading continuously instead of rejecting the stock.
        signal = (min(MAX_SCORE, score) - .5) * sqrt(min(1., bar.amount / FULL_AMOUNT))
    elif score < 0 and bar.close >= bar.open:
        # A large opening sell-off is not evidence of an exhausted upward move.
        pressure = _excess(bar.amount, amount) * _excess((bar.high - bar.low) / bar.open, width)
        if pressure <= .5:
            return previous
        signal = (max(-MAX_SCORE, score) - min(MAX_SCORE, 2 * pressure - 1)) / 2
    else:
        return previous
    factor = exp(SCALE * signal)
    return previous * factor / (1 - previous + previous * factor)


def changes(rows, base, trial, target):
    """Separate recovered rises from false alarms in each direction of a threshold crossing."""
    counts = dict(recovered=0, falseAlarms=0, missed=0, avoided=0)
    for row in rows:
        if row.get(target) is None:
            continue
        up = row[target] > 0
        if row[base] <= .5 < row[trial]:
            counts['recovered' if up else 'falseAlarms'] += 1
        elif row[trial] <= .5 < row[base]:
            counts['missed' if up else 'avoided'] += 1
    return counts
