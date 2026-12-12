"""Day-balanced conditional distribution of net returns at a fixed exit, with an unconditional control."""
from datetime import datetime
import hashlib
import json

import numpy as np
from sklearn.ensemble import ExtraTreesRegressor

from finscope_market_data.overnight.engine import TARGETS
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD

VERSION = 'overnight-net-distribution-v1'
PRIOR_DAYS = 8
QUANTILES = (.1, .5, .9)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def describe(y, weights):
    """One empirical CDF supplies all statistics, so the predicted quantiles cannot cross."""
    order = y.argsort()
    cumulative = weights[order].cumsum()
    indices = np.searchsorted(cumulative, QUANTILES)
    low, mid, high = y[order[indices]].tolist()
    mean = float(weights @ y)
    penalty = float(weights @ np.maximum(LOSS_THRESHOLD - y, 0.))
    return {'expected': mean, 'p10': low, 'median': mid, 'p90': high, 'profit': min(1., float(weights[y > 0].sum())),
            'loss': min(1., float(weights[y <= LOSS_THRESHOLD].sum())), 'downside': penalty, 'score': mean - penalty}


def design(rows):
    x = np.asarray([r['features'] for r in rows], dtype=float)
    return np.column_stack((np.nan_to_num(x, nan=0.), np.isnan(x)))


def conditional_weights(groups, live, y, prior):
    """Average the training observations' mass inside each reached leaf, then shrink to history."""
    x = design([r for group in groups for r, _, _ in group])
    forest = ExtraTreesRegressor(n_estimators=32, max_depth=4, min_samples_leaf=max(8, len(y) // 16),
                                 max_features=.65, random_state=42, n_jobs=1)
    forest.fit(x, y, sample_weight=prior)
    leaves = forest.apply(x)
    share = len(groups) / (len(groups) + PRIOR_DAYS)
    for reached in forest.apply(design(live)):
        mass = (leaves == reached) * prior[:, None]
        local = (mass / mass.sum(axis=0)).mean(axis=1)
        yield share * local + (1 - share) * prior


def predict(training, decision, live, cost, minimum, audit):
    targets = {}
    for target in TARGETS:
        groups = training[target]
        fit = audit(groups)
        targets[target] = fit
        if len(groups) < minimum:
            continue
        y = np.array([value for group in groups for _, value, _ in group])
        prior = np.array([1 / (len(groups) * len(group)) for group in groups for _ in group])
        fit['control'] = describe(y, prior)
        fit['rows'] = []
        for r, weights in zip(live, conditional_weights(groups, live, y, prior), strict=True):
            fit['rows'].append({'code': r['code'], 'reportId': r['reportId'],
                                'direction': None if r.get('priorOnly') else r['up'], **describe(y, weights)})
        fit['rows'].sort(key=lambda r: (-r['score'], r['code']))
    value = {'version': VERSION, 'asOf': decision.isoformat(), 'costBps': cost,
             'lossThreshold': LOSS_THRESHOLD, 'targets': targets}
    return {**value, 'fingerprint': digest(value)}


def valid(value, key, cost):
    try:
        decision = datetime.fromisoformat('T'.join(key))
        return bool(value and value.get('version') == VERSION and value['costBps'] == cost
                    and datetime.fromisoformat(value['asOf']) == decision
                    and value['fingerprint'] == digest({k: v for k, v in value.items() if k != 'fingerprint'})
                    and set(value['targets']) == set(TARGETS)
                    and all(not fit.get('rows') or datetime.fromisoformat(fit['through']) < decision
                            for fit in value['targets'].values()))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
