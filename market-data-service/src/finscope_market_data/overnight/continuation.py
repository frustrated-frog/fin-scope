"""Weekly price/volume challenger. The watch decision never changes the estimated probability."""
from collections import Counter
from datetime import date
from functools import lru_cache

import numpy as np
from scipy.special import expit
from sklearn.linear_model import LogisticRegression, Ridge

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight.direction_dataset import FEATURES

VERSION = 'overnight-continuation-v3'
TRAIN_DAYS, CALIBRATION_DAYS, TEST_DAYS = 80, 35, 30
MIN_PEERS = 20


def inputs(features):
    """Only decision-time measurements. Turnover is a proxy, not signed order flow."""
    x = np.asarray(features, dtype=float)
    if x.shape != (len(FEATURES),) or not np.isfinite(x).all():
        raise ValueError('Invalid direction features')
    last15, share, last5, last30, afternoon, position, drawdown, relative = x[[1, 5, 14, 15, 17, 18, 19, 22]]
    return [*x, -drawdown * max(0, relative), max(0, afternoon - drawdown) * -drawdown,
            (position - .5) * share, last5 - last15 / 3, last15 * relative,
            max(0, last5) * max(0, last5 - last30) * share]


@lru_cache(maxsize=512)
def following(day):
    return str(next_session(date.fromisoformat(day)))


def samples(panel, through, holding, *, verified=False):
    trades = {}
    if not holding:
        for r in panel['tradeRows']:
            if (r['target'] == '10:00' and r['exitAt'] == following(r['signalDate']) + 'T10:00:00'
                    and r['exitAt'] <= through and np.isfinite(r['actualNetReturn'])):
                key = r['signalDate'], r['instrumentCode']
                if verified and key in trades:
                    raise ValueError('Duplicate net return sample')
                trades[key] = r
    rows = []
    seen = set()
    for r in panel['directionRows']:
        day = r['signalDate']
        key = day, r['instrumentCode']
        if (r['exitAt'] > through or r['exitAt'] != following(day) + 'T15:00:00'
                or not np.isfinite(r['actualReturn'])):
            continue
        if key in seen:
            raise ValueError('Duplicate direction sample')
        seen.add(key)
        trade = trades.get(key)
        net = trade['actualNetReturn'] if trade and trade['features'][:14] == r['features'][:14] else None
        rows.append((day, r['exitAt'][:10], inputs(r['features']), r['actualReturn'] > 0, net,
                     r.get('trainingEligible', True) and not r.get('actionAffected')
                     and (not verified or r.get('actionsVerified') is True)))
    if not rows:
        return None
    days, exits, x, up, net, eligible = zip(*rows)
    return (np.asarray(days), np.asarray(exits), np.asarray(x), np.asarray(up),
            np.asarray(net, dtype=float), np.asarray(eligible, dtype=bool))


def weights(days):
    _, inverse, counts = np.unique(days, return_inverse=True, return_counts=True)
    return 1 / counts[inverse]


def metrics(up, watch, w):
    positive = w @ up
    called = w @ watch
    correct = w @ (watch & up)
    return {'recall': float(correct / positive) if positive else None,
            'precision': float(correct / called) if called else None,
            'falsePositive': float(w @ (watch & ~up) / (w @ ~up)) if w @ ~up else None,
            'callRate': float(called / w.sum())}


def threshold(prob, up, days):
    """Maximize coverage subject to a false-positive budget on BOTH chronological halves."""
    middle = sorted(set(days))[len(set(days)) // 2]
    parts = [(mask, weights(days[mask])) for mask in (days < middle, days >= middle)]
    options = []
    for cut in range(1, 101):
        found = 0.
        for mask, w in parts:
            negative = ~up[mask]
            if not negative.any() or not up[mask].any():
                return 1.
            called = prob[mask] >= cut / 100
            if np.average(called[negative], weights=w[negative]) > .25:
                break
            found += w @ (called & ~negative)
        else:
            # Retain the stricter decision when it misses no additional gains.
            options.append((found, cut))
    return max(options)[1] / 100 if options else 1.


def probability(z, model):
    return expit(model['classifier'].decision_function(z) + model['offset'])


def scale(x, model):
    return np.clip((x - model['center']) / model['spread'], -4, 4)


def fit(data, before):
    days, exits, x, up, net, eligible = data
    available = eligible & (exits < before)
    counts = Counter(days[available])
    dates = sorted(day for day, n in counts.items() if n >= MIN_PEERS)
    if len(dates) < TRAIN_DAYS + CALIBRATION_DAYS:
        return None
    split = dates[-CALIBRATION_DAYS]
    train = available & np.isin(days, dates[:-CALIBRATION_DAYS]) & (exits < split)
    cal = available & np.isin(days, dates[-CALIBRATION_DAYS:])
    n_days = len(np.unique(days[train]))
    if n_days < TRAIN_DAYS or len(np.unique(up[train])) != 2:
        return None
    w = weights(days[train])
    center = np.average(x[train], axis=0, weights=w)
    spread = np.sqrt(np.average((x[train] - center)**2, axis=0, weights=w))
    model = {'center': center, 'spread': np.maximum(spread, 1e-8)}
    z = scale(x, model)
    classifier = LogisticRegression(C=.2, max_iter=200).fit(z[train], up[train], sample_weight=w)
    # One regularized intercept update adapts the base rate, without changing stock order.
    p = classifier.predict_proba(z[cal])[:, 1]
    wc = weights(days[cal])
    offset = float((wc @ (up[cal] - p)) / (wc @ (p * (1 - p)) + CALIBRATION_DAYS / 4))
    model.update(classifier=classifier, offset=offset)
    cut = threshold(probability(z[cal], model), up[cal], days[cal])
    rank = train & np.isfinite(net)
    rank_days = Counter(days[rank])
    rank &= np.isin(days, [d for d, n in rank_days.items() if n >= MIN_PEERS])
    ranker = None
    if len(np.unique(days[rank])) >= TRAIN_DAYS:
        # Compare securities within the same session. Remove the daily intercept from both X and Y.
        _, group, count = np.unique(days[rank], return_inverse=True, return_counts=True)
        matrix = np.column_stack((z[rank], np.clip(net[rank], -.10, .10)))
        sums = np.zeros((len(count), matrix.shape[1]))
        np.add.at(sums, group, matrix)
        centered = matrix - (sums / count[:, None])[group]
        ranker = Ridge(alpha=30, fit_intercept=False).fit(
            centered[:, :-1], centered[:, -1], sample_weight=1 / count[group])
    audit = {'trainingDays': n_days, 'samples': int(train.sum()), 'trainingThrough': str(max(exits[train])),
             'calibrationStart': str(split), 'calibrationThrough': str(max(exits[cal])),
             'calibrationDays': CALIBRATION_DAYS, 'threshold': cut, 'rankSamples': int(rank.sum()) if ranker else 0}
    return {**model, 'ranker': ranker, 'audit': audit}


def train(panel, through, holding):
    data = samples(panel, through, holding)
    if data is None:
        return None
    days, _, x, up, net, _ = data
    dates = sorted(set(days))
    if len(dates) < TRAIN_DAYS + CALIBRATION_DAYS + TEST_DAYS:
        return None
    start = dates[-TEST_DAYS]
    diagnostic = fit(data, start)
    latest = fit(data, '9999-12-31')
    if diagnostic is None or latest is None:
        return None
    # Preserve the unfiltered test population, including ex-dates. Refit separately for next week.
    test = days >= start
    w = weights(days[test])
    z = scale(x[test], diagnostic)
    prob = probability(z, diagnostic)
    holdout = {'start': str(start), 'end': str(dates[-1]), 'days': TEST_DAYS, 'samples': int(test.sum()),
               'calibrationThrough': diagnostic['audit']['calibrationThrough'],
               'threshold': diagnostic['audit']['threshold'], 'upRate': float(np.average(up[test], weights=w)),
               'brier': float(np.average((prob - up[test])**2, weights=w)),
               **metrics(up[test], prob >= diagnostic['audit']['threshold'], w)}
    if diagnostic['ranker'] is not None:
        scores = diagnostic['ranker'].predict(z)
        excess = []
        for day in dates[-TEST_DAYS:]:
            pool = days[test] == day
            returns = net[test][pool]
            top = np.argsort(-scores[pool], kind='stable')[:3]
            if np.isfinite(returns).sum() >= MIN_PEERS and np.isfinite(returns[top]).all():
                excess.append(float(returns[top].mean() - np.nanmean(returns)))
        if excess:
            holdout.update(rankDays=len(excess), topExcess=sum(excess) / len(excess))
    latest['audit']['holdout'] = holdout
    return latest
