"""Shadow opening-direction probability, conditional on a non-flat price and prior shape evidence."""
from math import exp, isfinite
from statistics import fmean, stdev

import numpy as np

from finscope_market_data.overnight import continuation, opening_ceiling, opening_flat, opening_update
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'opening-resolution-v1'
FIELD = 'resolutionProbability'
MAX_LOG_ODDS = .06


def strength(stats):
    """Estimate within-day response. A market-wide rise contributes no cross-stock evidence."""
    covariance, variance = zip(*stats.values())
    spread = fmean(variance)
    if spread <= 1.e-8:
        return 0.
    # Deduct one standard error across dates, not across individual stocks. Halve the slope
    # and convert the local probability slope to log-odds at p=1/2 (derivative 1/4).
    lower = fmean(covariance) - stdev(covariance) / len(stats) ** .5
    return min(MAX_LOG_ODDS, max(0., 2 * lower / spread))


def fit(sample, cohort, shape, observations):
    prior = opening_flat.fit(sample, cohort['trainingId'])
    if not opening_flat.valid(prior, cohort) or prior['days'] != opening_update.CALIBRATION_DAYS:
        return None
    actual = {(d, c): y > 0 for d, c, _, y in sample}
    dates, values = zip(*[(d, x) for d, _, x in observations])
    up = np.asarray([actual[d, c] for d, c, _ in observations])
    wick, amount, trend = continuation.scale(np.asarray(values), shape).T
    scores = (wick - amount + trend) / 3
    sessions, index, counts = np.unique(dates, return_inverse=True, return_counts=True)
    if len(sessions) < prior['days'] // 2:
        return None
    centered = scores - (np.bincount(index, weights=scores) / counts)[index]
    response = up - (np.bincount(index, weights=up) / counts)[index]
    cov = np.bincount(index, weights=centered * response) / counts
    variance = np.bincount(index, weights=centered ** 2) / counts
    stats = {str(d): [float(c), float(v)] for d, c, v in zip(sessions, cov, variance)}
    return {'version': VERSION, 'shapeId': shape['trainingId'], 'prior': prior,
            'stats': stats, 'statsId': digest(stats), 'strength': strength(stats)}


def valid(model, cohort, shape):
    if (not isinstance(model, dict) or model.get('version') != VERSION
            or cohort.get('days') != opening_update.CALIBRATION_DAYS
            or not opening_flat.valid(model.get('prior'), cohort)
            or (cohort.get('flat') and cohort['flat'] != model['prior'])
            or not shape.get('trainingId') or model.get('shapeId') != shape['trainingId']):
        return False
    stats = model.get('stats')
    if not isinstance(stats, dict) or not cohort['days'] // 2 <= len(stats) <= cohort['days']:
        return False
    for day, pair in stats.items():
        if (not isinstance(day, str) or len(day) != 10 or not cohort['start'] <= day <= cohort['through']
                or not isinstance(pair, list) or len(pair) != 2
                or not all(type(x) in (float, int) and isfinite(x) for x in pair) or pair[1] < 0):
            return False
    return (model.get('statsId') == digest(stats) and type(model.get('strength')) in (float, int)
            and model['strength'] == strength(stats))


def predict(model, base, bar, score, limits):
    risk = opening_flat.price_mass(bar)
    if risk is None:
        return base
    # Restore the prior proportion of rises among non-flat prices before applying
    # the current stock's tie risk. Shrink the resulting rate in the same way as the base.
    prior = model['prior']
    conditional = min(1., prior['upRate'] / (1 - prior['flatRate']))
    adjusted = .5 + (conditional * (1 - risk) - .5) / 3
    p = (base + adjusted) / 2
    if opening_ceiling.at_ceiling(limits, bar):
        # The ranking sentinel at the ceiling must not penalize the same fact twice.
        return p / 2
    if score is None or not model['strength']:
        return p
    factor = exp(model['strength'] * score)
    return p * factor / (1 - p + p * factor)
