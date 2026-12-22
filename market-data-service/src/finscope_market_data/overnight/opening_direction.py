"""Direction challenger fitted only on earlier, deduplicated original tail cohorts."""
from collections import Counter, defaultdict
from statistics import fmean

import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.overnight import continuation, opening_update
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import MIN_DAYS, MIN_PEERS

VERSION = 'opening-cohort-direction-v1'
BASE = 'baseProbability'
COHORT = 'cohortProbability'
ACTIVITY = 'activityProbability'
TYPICAL = 'typicalProbability'
FIELDS = (BASE, COHORT, ACTIVITY, TYPICAL)


def fit(holdout, day, *, minimum_days=opening_update.CALIBRATION_DAYS):
    rows = sorted(row for row in holdout if row[0] < day)
    if len({r[:2] for r in rows}) != len(rows):
        raise ValueError('Duplicate cohort direction sample')
    counts = Counter(row[0] for row in rows)
    dates = sorted(d for d, count in counts.items() if count >= MIN_PEERS)
    if len(dates) < minimum_days:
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


def select(observations, day, *, by_cutoff=None, include_typical=False):
    """Select once before taking quotes, using only paired, verified forward observations."""
    batches = defaultdict(dict)
    for session, code, actual, probabilities in observations:
        if session >= day:
            continue
        if code in batches[session]:
            raise ValueError('Duplicate forward direction observation')
        batches[session][code] = (actual > 0, probabilities)
    dates = sorted(d for d, rows in batches.items() if len(rows) >= MIN_PEERS)[-opening_update.CALIBRATION_DAYS:]
    rows = [list(batches[d].values()) for d in dates]
    n = sum(map(len, rows))
    up = sum(actual for batch in rows for actual, _ in batch)
    result = {'field': BASE, 'days': len(dates), 'samples': n, 'through': dates[-1] if dates else None,
              'constantCorrect': max(up, n - up), 'evidenceId': digest({d: batches[d] for d in dates})}
    if len(dates) < MIN_DAYS:
        return result
    scores = {}
    correct = {}
    for key in FIELDS:
        # Never infer missing scores on plans frozen before a model was introduced.
        if key == TYPICAL and (not include_typical or any(key not in p for batch in rows for _, p in batch)):
            continue
        correct[key] = [sum((p[key] > .5) == actual for actual, p in batch) for batch in rows]
        gains = [v - b for v, b in zip(correct[key], correct[BASE])]
        scores[key] = {'correct': sum(correct[key]), 'withoutBest': sum(gains) - max(gains),
                       'dailyAccuracy': fmean(v / len(batch) for v, batch in zip(correct[key], rows)),
                       'brier': fmean(fmean((p[key] - actual) ** 2 for actual, p in batch) for batch in rows)}
    result['scores'] = scores
    base = scores[BASE]
    per_cutoff = {}
    for cutoff, records in (by_cutoff or {}).items():
        paired = [(d, c, move, p) for d, c, move, p in records if d in dates]
        if not paired:
            continue
        hits = {key: sum((p[key] > .5) == (move > 0) for _, _, move, p in paired)
                for key in scores if all(key in p for _, _, _, p in paired)}
        per_cutoff[cutoff] = {'samples': len(paired), 'correct': hits, 'evidenceId': digest(paired)}
    result['byCutoff'] = per_cutoff
    # One quote and one forecast per stock. A win on one list cannot cover a loss on the other.
    eligible = [key for key, score in scores.items()
                if score['withoutBest'] > 0 and score['correct'] > result['constantCorrect']
                and score['dailyAccuracy'] > base['dailyAccuracy'] and score['brier'] < base['brier']
                and all(s['correct'].get(key, -1) >= s['correct'][BASE] for s in per_cutoff.values())]
    if eligible:
        result['field'] = max(eligible, key=lambda k: (scores[k]['correct'], -scores[k]['brier']))
    return result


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
