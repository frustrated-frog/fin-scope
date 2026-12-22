"""Estimate both one-percent tails of the 09:35 to 10:00 price move."""
from math import log
from statistics import fmean

import numpy as np
from scipy.special import softmax
from sklearn.linear_model import LogisticRegression

from finscope_market_data.overnight import continuation, opening_update
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'opening-extremes-v1'
MOVE = .01
FIELDS = ('strongProbability', 'dropProbability', 'strongPrior')


def shape(features):
    move, magnitude, width, position, amount = features[:5]
    return [log(width), magnitude / width, move / width, position, amount]


def fit(samples, day):
    rows, dates = opening_update.sample_before(samples, day)
    if len(dates) < opening_update.TRAIN_DAYS + opening_update.CALIBRATION_DAYS:
        return None
    days, _, raw, moves = map(np.asarray, zip(*rows))
    train = days < dates[-opening_update.CALIBRATION_DAYS]
    # Match settlement precision when a price ratio lands exactly on the boundary.
    moves = np.round(moves, 12)
    labels = np.where(moves >= MOVE, 1, np.where(moves <= -MOVE, -1, 0))
    if len(np.unique(labels[train])) < 3 or len(np.unique(labels[~train])) < 3:
        return None
    x = np.asarray([shape(row) for row in raw])
    weights = continuation.weights(days[train])
    center = np.average(x[train], axis=0, weights=weights)
    spread = np.sqrt(np.average((x[train] - center) ** 2, axis=0, weights=weights))
    model = {'version': VERSION, 'trainingId': digest(rows), 'center': center.tolist(),
             'spread': np.maximum(spread, 1.e-8).tolist()}
    z = continuation.scale(x, model)
    classifier = LogisticRegression(C=.12, max_iter=200).fit(z[train], labels[train], sample_weight=weights)
    # Correct class odds for the change from individual histories to actual tail cohorts.
    calibration = continuation.weights(days[~train])
    observed = np.average(labels[~train, None] == classifier.classes_, axis=0, weights=calibration)
    predicted = np.average(classifier.predict_proba(z[~train]), axis=0, weights=calibration)
    if not np.all(predicted > 0):
        return None
    model.update(coef=classifier.coef_.tolist(), bias=(classifier.intercept_ + np.log(observed / predicted)).tolist(),
                 strongPrior=float(observed[2]))
    return model


def predict(model, bar):
    z = continuation.scale(np.asarray(shape(opening_update.features(bar))), model)
    down, _, up = softmax(np.asarray(model['coef']) @ z + model['bias'])
    return {'strongProbability': float(up), 'dropProbability': float(down), 'strongPrior': model['strongPrior']}


def mark(rows):
    """Fix both comparisons from the closed quote set, independent of exit availability."""
    paired = [r for r in rows if 'strongProbability' in r and 'cohortProbability' in r]
    for row in paired:
        row['strongAlert'] = row['strongProbability'] > max(row['strongPrior'], row['dropProbability'])
    count = sum(r['strongAlert'] for r in paired)
    for i, row in enumerate(sorted(paired, key=lambda r: -r['cohortProbability'])):
        row['matchedAlert'] = i < count
    if len(paired) < MIN_PEERS:
        return
    # If the two-sided control does just as well, volatility may explain the result.
    quarter = len(paired) // 4
    for key, order in (
        ('directionRank', lambda r: -r['cohortProbability']),
        ('swingRank', lambda r: -(r['strongProbability'] + r['dropProbability'])),
        ('strongRank', lambda r: -r['strongProbability']),
    ):
        for i, row in enumerate(sorted(paired, key=order)[:quarter], 1):
            row[key] = i


def compare(windows):
    # Only closed collection windows have a final matched shortlist.
    batches = [[r for r in window['rows'] if 'matchedAlert' in r] for window in windows]
    quotes = [row for batch in batches for row in batch]
    if not quotes:
        return None
    settled = [[r for r in batch if r['status'] == 'SETTLED'] for batch in batches]
    days = [batch for batch in settled if batch]
    paired = [row for batch in days for row in batch]
    strong = sum(r['actualMove'] >= MOVE for r in paired)

    def score(field):
        selected = [r for r in paired if r.get(field)]
        hits = sum(r['actualMove'] >= MOVE for r in selected)
        return {'alerts': sum(bool(r.get(field)) for r in quotes), 'settled': len(selected), 'hits': hits,
                'missed': strong - hits, 'falseAlarms': len(selected) - hits,
                'nonUp': sum(r['actualMove'] <= 0 for r in selected),
                'drops': sum(r['actualMove'] <= -MOVE for r in selected),
                'verified': sum(r['verified'] for r in selected),
                'verifiedHits': sum(r['verified'] and r['actualMove'] >= MOVE for r in selected)}

    def brier(field):
        if days:
            return fmean(fmean((r[field] - (r['actualMove'] >= MOVE)) ** 2 for r in batch) for batch in days)
        return None

    return {'version': VERSION, 'days': len(days), 'quotes': len(quotes), 'samples': len(paired),
            'strong': strong, 'brier': brier('strongProbability'), 'priorBrier': brier('strongPrior'),
            'direction': score('matchedAlert'), 'trial': score('strongAlert'),
            'quarter': {'direction': score('directionRank'), 'swing': score('swingRank'), 'trial': score('strongRank')}}
