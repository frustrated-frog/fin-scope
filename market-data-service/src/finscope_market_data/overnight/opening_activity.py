"""Estimate the sign of the 09:35–10:00 return using stock-specific opening activity."""
from collections import defaultdict
from datetime import date
from functools import lru_cache
from math import expm1, log
from statistics import median

import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import continuation, opening_shape, opening_update
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'opening-activity-v1'
TYPICAL_VERSION = 'opening-typical-v1'
LOOKBACK = 10
TYPICAL_SLOPE = .06


@lru_cache(maxsize=256)
def previous_dates(day, lookback=LOOKBACK):
    cursor = date.fromisoformat(day)
    dates = []
    for _ in range(lookback):
        cursor = previous_session(cursor)
        if cursor is None:
            break
        dates.append(str(cursor))
    return tuple(dates)


def reference(day, history):
    """Only the prior ten exchange sessions. Never reach further back to fill a gap."""
    return reference_on(previous_dates(day), history)


def reference_on(dates, history):
    """Use the given exchange dates in reverse chronological order, including missing sessions."""
    dates = dates[:LOOKBACK]
    first = [history[d][0] for d in dates if d in history]
    if len(first) < LOOKBACK // 2:
        return None, None
    opening, move = history.get(dates[0], (None, None))
    moves = [history[d][1] for d in dates if d in history and history[d][1] is not None]
    typical = (opening.amount, median(moves)) if opening and len(moves) >= LOOKBACK // 2 else None
    activity = (move, median((b.high - b.low) / b.open for b in first), median(b.amount for b in first))
    return activity, typical


def references(db, requests, *, typical=None):
    """Read each symbol once. The reference for each observation ends before its own session."""
    for code, sessions in sorted(requests.items()):
        prior = previous_dates(min(sessions))
        start = prior[-1] if prior else min(sessions)
        history = {}
        for d, stamp, bar in opening_update.bars(db, code, start, max(sessions)):
            if stamp == opening_update.START:
                history[d] = (bar, None)
            elif d in history:
                opening = history[d][0]
                history[d] = (opening, bar.close / opening.close - 1)
        for session in sorted(sessions):
            activity, prior = reference(session, history)
            if typical is not None and prior:
                typical[session, code] = prior
            if activity:
                yield (session, code), activity


def features(measurements, reference):
    if reference is None:
        return [None, None, None]
    move, width, amount = reference
    return [move, log(measurements[2] / width), log(expm1(measurements[4]) / amount)]


def typical_features(amount, reference):
    prior_amount, typical_move = reference
    return [log(amount / prior_amount), typical_move]


def fit_typical(sample, references, names, day, cohort):
    # Keep the original cohort's level. Fixed opposite signs avoid fitting two unstable slopes
    # on as few as twenty independent market sessions.
    data = [(d, c, typical_features(expm1(x[4]), references[d, c]))
            for d, c, x, _ in sample if (d, c) in references]
    if len({d for d, _, _ in data}) < cohort['days'] // 2:
        return None
    days, _, x = map(np.asarray, zip(*data))
    weights = continuation.weights(days)
    center = np.average(x, axis=0, weights=weights)
    spread = np.sqrt(np.average((x - center) ** 2, axis=0, weights=weights))
    return {'version': TYPICAL_VERSION, 'cohortId': cohort['trainingId'], 'trainingId': digest(data),
            'center': center.tolist(), 'spread': np.maximum(spread, 1.e-8).tolist(),
            'coef': [-TYPICAL_SLOPE, TYPICAL_SLOPE], 'bias': cohort['bias'],
            'references': {c: references[day, c] for c in names if (day, c) in references}}


def fit(db, holdout, names, day, cohort):
    if not cohort:
        return None
    sample = sorted(r for r in holdout if cohort['start'] <= r[0] <= cohort['through'] and r[0] < day)
    if (len(sample) != cohort['samples'] or len({r[:2] for r in sample}) != len(sample)
            or digest([(d, c, x[:5], y) for d, c, x, y in sample]) != cohort['trainingId']):
        raise ValueError('Opening activity and direction training cohorts differ')
    requests = defaultdict(set)
    for d, code, _, _ in sample:
        requests[code].add(d)
    for code in names:
        requests[code].add(day)
    typical = {}
    refs = dict(references(db, requests, typical=typical))
    data = [(d, code, features(x, refs.get((d, code))), y) for d, code, x, y in sample]
    x = np.asarray([row[2] for row in data], dtype=float)
    days, _, _, moves = zip(*data)
    w = continuation.weights(np.asarray(days))
    mass = w @ np.isfinite(x)
    if np.any(mass == 0):
        return None
    center = np.nansum(w[:, None] * x, axis=0) / mass
    spread = np.sqrt(np.nansum(w[:, None] * (x - center) ** 2, axis=0) / mass)
    model = {'version': VERSION, 'trainingId': digest(data), 'cohortId': cohort['trainingId'],
             'center': center.tolist(), 'spread': np.maximum(spread, 1.e-8).tolist(),
             'references': {code: refs[day, code] for code in names if (day, code) in refs}}
    # A missing previous close contributes no evidence, not a synthetic flat return.
    z = np.nan_to_num(continuation.scale(x, model))
    classifier = LogisticRegression(C=.12, max_iter=200).fit(z, np.asarray(moves) > 0, sample_weight=w)
    # Test only the reversal hypothesis. Disable contrary slopes rather than extrapolating them.
    model.update(coef=np.minimum(classifier.coef_[0], 0.).tolist(), bias=float(classifier.intercept_[0]) / 3)
    model['typical'] = fit_typical(sample, typical, names, day, cohort)
    if model['typical']:
        shape = opening_shape.fit(sample, refs, typical, names, day, cohort)
        if shape:
            model['shape'] = shape
    return model


def predict(model, code, bar, fallback):
    reference = model['references'].get(code)
    if reference is None:
        return fallback
    x = np.asarray(features(opening_update.features(bar), reference), dtype=float)
    z = np.nan_to_num(continuation.scale(x, model))
    return float(.5 + .5 * np.tanh((z @ model['coef'] + model['bias']) / 2))


def predict_typical(model, code, bar, fallback):
    reference = model['references'].get(code)
    if reference is None:
        return fallback
    z = continuation.scale(np.asarray(typical_features(bar.amount, reference)), model)
    return float(.5 + .5 * np.tanh((z @ model['coef'] + model['bias']) / 2))
