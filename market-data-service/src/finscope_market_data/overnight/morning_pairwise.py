"""Research only. Learn within-scan order after both tail forecasts have been issued."""
from math import sqrt

import numpy as np
from scipy.stats import rankdata
from sklearn.linear_model import LogisticRegression

from finscope_market_data.overnight.tail_selection import CUTOFFS, MIN_PEERS

VERSION = 'overnight-morning-pairwise-v1'
MIN_TRAINING_DAYS = 60


def ranked_inputs(panel, mode, index):
    """Keep the last usable cutoff for each stock. Rank before checking for a trade outcome."""
    latest = {}
    for cut in CUTOFFS:
        for row in panel.lists[mode][index][cut]:
            code = row['code']
            vector = panel.x[cut][index, panel.index[code]]
            if np.isfinite(vector[0]):
                latest[code] = cut
    keys = sorted(latest.items())
    if not keys:
        return keys, None
    data = np.stack([panel.x[cut][index, panel.index[code]] for code, cut in keys])
    return keys, standardize(data)


def standardize(data):
    if not np.isfinite(data).all():
        raise ValueError('Incomplete morning ranking features')
    ranks = rankdata(data, axis=0, method='average')
    return ((ranks - .5) / len(data) - .5) * sqrt(12)


def differences(panel, index, keys, features, *, eligible=None):
    """All up versus non-up pairs in one earlier list. A flat price is a non-rise."""
    moves = np.asarray([panel.moves[cut][index, panel.index[code]] for code, cut in keys])
    valid = np.isfinite(moves)
    if eligible is not None:
        valid &= np.asarray([code in eligible for code, _ in keys], dtype=bool)
    if valid.sum() < MIN_PEERS:
        return None
    positive = features[valid & (moves > 0)]
    negative = features[valid & (moves <= 0)]
    if not len(positive) or not len(negative):
        return None
    return (positive[:, None, :] - negative[None, :, :]).reshape(-1, features.shape[1])


def fit(dates, blocks, first, before):
    """A signal at t exits at t+1. Even the exit day must be strictly before refitting."""
    if not 0 <= first < before < len(dates):
        raise ValueError('Invalid morning pairwise fit boundary')
    usable = [(i, blocks[i]) for i in range(first, before - 1) if blocks[i] is not None]
    audit = dict(asOf=str(dates[before]), lower=str(dates[first]), days=len(usable))
    if len(usable) < MIN_TRAINING_DAYS:
        return audit
    indices, parts = zip(*usable)
    pairs = np.vstack(parts)
    # Both orientations together contribute unit weight per day, regardless of list size.
    weights = np.concatenate([np.full(len(part), .5 / len(part)) for part in parts])
    model = LogisticRegression(fit_intercept=False, C=.2, max_iter=300, tol=1e-9)
    model.fit(np.vstack((pairs, -pairs)), np.repeat([1, 0], len(pairs)), sample_weight=np.tile(weights, 2))
    if model.n_iter_[0] >= model.max_iter or not np.isfinite(model.coef_).all():
        raise ValueError('Morning pairwise rank fit did not converge')
    return dict(**audit, first=str(dates[indices[0]]), through=str(dates[indices[-1] + 1]),
                pairs=len(pairs), coefficients=model.coef_[0].tolist())


def choose(issued, inputs, model):
    """Use the shrinkage call count on the complete list. Neither score nor quota uses exits."""
    keys, features = inputs
    if keys != [(r['code'], r['cutoff']) for r in issued]:
        raise ValueError('Pairwise ranking and original morning lists differ')
    if any(not 0 <= r['trial'] <= 1 for r in issued):
        raise ValueError('Invalid probability for morning quota')
    before = {r['code'] for r in issued if r['trial'] > .5}
    if len(keys) < MIN_PEERS:
        return before, 'SHORT', {}
    if 'coefficients' not in model:
        return before, 'UNTRAINED', {}
    scores = features @ np.asarray(model['coefficients'])
    if not np.isfinite(scores).all():
        raise ValueError('Invalid morning pair score')
    values = {code: float(s) for (code, _), s in zip(keys, scores, strict=True)}
    ordered = sorted(values, key=values.get, reverse=True)
    k = len(before)
    if 0 < k < len(ordered) and values[ordered[k - 1]] == values[ordered[k]]:
        return before, 'TIED', values
    return set(ordered[:k]), 'RANKED', values
