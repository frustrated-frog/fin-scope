"""Direction challenger fitted only on earlier, deduplicated original tail cohorts."""
from collections import Counter

import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.overnight import continuation, opening_update
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'opening-cohort-direction-v1'


def fit(holdout, day):
    rows = sorted(row for row in holdout if row[0] < day)
    if len({r[:2] for r in rows}) != len(rows):
        raise ValueError('Duplicate cohort direction sample')
    counts = Counter(row[0] for row in rows)
    dates = sorted(d for d, count in counts.items() if count >= MIN_PEERS)
    if len(dates) < opening_update.CALIBRATION_DAYS:
        return None
    dates = dates[-opening_update.CALIBRATION_DAYS:]
    sample = [(d, code, x[:5], move) for d, code, x, move in rows if d in dates]
    days, _, features, moves = map(np.asarray, zip(*sample))
    up = moves > 0
    if len(np.unique(up)) != 2:
        return None
    weights = continuation.weights(days)
    center = np.average(features, axis=0, weights=weights)
    spread = np.sqrt(np.average((features - center) ** 2, axis=0, weights=weights))
    model = {'version': VERSION, 'start': dates[0], 'through': dates[-1], 'days': len(dates),
             'samples': len(sample), 'trainingId': digest(sample),
             'center': center.tolist(), 'spread': np.maximum(spread, 1.e-8).tolist()}
    # Only the five first-bar measurements. Shrink the noisy market level towards even odds.
    direction = LogisticRegression(C=.12, max_iter=200).fit(
        continuation.scale(features, model), up, sample_weight=weights)
    model.update(coef=direction.coef_[0].tolist(), bias=float(direction.intercept_[0]) / 3)
    return model


def predict(model, bar):
    z = continuation.scale(np.asarray(opening_update.features(bar)[:5]), model)
    return float(.5 + .5 * np.tanh((z @ model['coef'] + model['bias']) / 2))


def rank(rows):
    """Fix both shortlists from the same quotes, before looking at settlement or exclusions."""
    paired = [r for r in rows if 'cohortProbability' in r and 'probability' in r]
    if len(paired) < MIN_PEERS:
        return
    for field, key in (('probability', 'baseRank'), ('cohortProbability', 'cohortRank')):
        # Stable sort preserves original list order on exact ties.
        ordered = sorted(paired, key=lambda r: -r[field])
        for i, row in enumerate(ordered[:len(paired) // 4], 1):
            row[key] = i
