"""Weekly, day-balanced classifiers chosen on purged walk-forward predictions."""
from datetime import date

import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import continuation
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD

VERSION = 'overnight-regime-v1'
STATES = ('BROAD_UP', 'MIXED', 'BROAD_DOWN')
ARMS = ('long', 'recent', 'state')
RECENT_DAYS, STATE_DAYS = 40, 20
FOLD_DAYS, FOLDS = 20, 3
MIN_VALIDATION, PRIOR_DAYS = 8, 12


def regime_for(breadth):
    return 'BROAD_UP' if breadth >= .6 else 'BROAD_DOWN' if breadth <= .4 else 'MIXED'


def market(day, context):
    previous = previous_session(date.fromisoformat(day))
    if previous is None:
        return None
    value = context.get(str(previous)) or {}
    breadth, count = value.get('upShare'), value.get('count')
    if (type(count) is not int or count < continuation.MIN_PEERS
            or type(breadth) not in (int, float) or not 0 <= breadth <= 1):
        return None
    return {'date': str(previous), 'breadth': breadth, 'count': count, 'regime': regime_for(breadth)}


def classifier(x, y, days):
    if not y.any() or y.all():
        return None
    w = continuation.weights(days)
    center = np.average(x, axis=0, weights=w)
    spread = np.sqrt(np.average((x - center) ** 2, axis=0, weights=w))
    model = {'center': center, 'spread': np.maximum(spread, 1e-8), 'offset': 0.}
    z = continuation.scale(x, model)
    model['classifier'] = LogisticRegression(C=.2, max_iter=200).fit(z, y, sample_weight=w)
    return model


def fit(data, before):
    days, exits, x, y, states, eligible = data
    known = eligible & (exits < before)
    dates, counts = np.unique(days[known], return_counts=True)
    dates = dates[counts >= continuation.MIN_PEERS]
    if len(dates) < continuation.TRAIN_DAYS:
        return None
    train = known & np.isin(days, dates)

    def build(mask):
        return classifier(x[mask], y[mask], days[mask])

    pooled = build(train)
    if pooled is None:
        return None
    recent = build(train & (days >= dates[-RECENT_DAYS]))
    stats = {'start': str(dates[0]), 'end': str(dates[-1]), 'through': str(max(exits[train])),
             'days': len(dates), 'samples': int(train.sum()), 'recentAvailable': recent is not None}
    result = {'long': pooled, 'recent': recent, 'audit': stats, 'states': {}}
    for state in STATES:
        mask = train & (states == state)
        n = len(np.unique(days[mask]))
        expert = build(mask) if n >= STATE_DAYS else None
        result['states'][state] = {'expert': expert, 'days': n, 'weight': n / (n + STATE_DAYS) if expert else 0.}
    return result


def probabilities(fit, x, state):
    def predict(model):
        return continuation.probability(continuation.scale(x, model), model)

    pooled = predict(fit['long'])
    recent = predict(fit['recent']) if fit['recent'] else pooled
    local = fit['states'][state]
    blended = pooled
    if local['expert']:
        blended = pooled + local['weight'] * (predict(local['expert']) - pooled)
    return {'long': pooled, 'recent': recent, 'state': blended}


def score(data, fitted, dates):
    days, _, x, y, states, _ = data
    scores = []
    # Include hard outcomes in evaluation even if corporate actions exclude them from fitting.
    for state in STATES:
        mask = np.isin(days, dates) & (states == state)
        if not mask.any():
            continue
        prob = probabilities(fitted, x[mask], state)
        errors = {key: (values - y[mask]) ** 2 for key, values in prob.items()}
        for day in np.unique(days[mask]):
            group = days[mask] == day
            scores.append({'day': str(day), 'regime': state, 'samples': int(group.sum()),
                           **{k: float(e[group].mean()) for k, e in errors.items()}})
    return scores


def select(scores):
    """Use the pooled validation error as a prior. Thin states retain the long model."""
    means = {arm: sum(row[arm] for row in scores) / len(scores) for arm in ARMS}
    choices = {}
    for state in STATES:
        group = [row for row in scores if row['regime'] == state]
        shrunk = {arm: (sum(row[arm] for row in group) + PRIOR_DAYS * means[arm]) / (len(group) + PRIOR_DAYS)
                  for arm in ARMS}
        winner = min(ARMS, key=shrunk.get) if len(group) >= MIN_VALIDATION else 'long'
        choices[state] = {'days': len(group), 'selected': winner, 'scores': shrunk}
    return choices


def train_target(data):
    days, exits, *_ = data
    dates = np.unique(days)
    if len(dates) < continuation.TRAIN_DAYS + FOLD_DAYS * (FOLDS + 1):
        return None
    test = dates[-FOLD_DAYS:]
    validation = np.unique(days[exits < test[0]])[-FOLD_DAYS * FOLDS:]
    if len(validation) < FOLD_DAYS * FOLDS:
        return None
    scores, folds = [], []
    for block in np.split(validation, FOLDS):
        model = fit(data, block[0])
        if model is None:
            return None
        scores.extend(score(data, model, block))
        folds.append({'start': str(block[0]), 'end': str(block[-1]), 'trainingThrough': model['audit']['through'],
                      'labelsThrough': str(max(exits[np.isin(days, block)]))})
    choices = select(scores)
    diagnostic = fit(data, test[0])
    latest = fit(data, '9999-12-31')
    if not diagnostic or not latest:
        return None
    results = score(data, diagnostic, test)
    brier = {key: sum(r[key] for r in results) / len(results) for key in ARMS}
    brier['adaptive'] = sum(r[choices[r['regime']]['selected']] for r in results) / len(results)
    holdout = {'start': str(test[0]), 'end': str(test[-1]), 'days': len(results), 'brier': brier,
               'samples': sum(r['samples'] for r in results), 'trainingThrough': diagnostic['audit']['through']}
    # Freeze the selector before the holdout. Only coefficients are refit for next week's forecasts.
    for state, choice in choices.items():
        local = latest['states'][state]
        choice.update(trainingDays=local['days'], weight=local['weight'], validationChoice=choice['selected'])
        if ((choice['selected'] == 'state' and not local['expert'])
                or (choice['selected'] == 'recent' and not latest['recent'])):
            choice['selected'] = 'long'
            choice['fallback'] = True
    latest['audit'].update(folds=folds, choices=choices, holdout=holdout)
    return latest


def train(panel, through, context, universe):
    data = continuation.samples(panel, through, False, verified=True)
    if data is None or not universe:
        return None
    days, exits, x, up, net, eligible = data
    values = {day: market(str(day), context) for day in np.unique(days)}
    states = np.asarray([(values[day] or {}).get('regime', '') for day in days])
    models = {}
    for target, labels in [('up', up), ('loss', net <= LOSS_THRESHOLD)]:
        valid = states != ''
        if target == 'loss':
            valid &= np.isfinite(net)
        fitted = train_target(tuple(a[valid] for a in (days, exits, x, labels, states, eligible)))
        if fitted:
            models[target] = fitted
    if not models:
        return None
    return {'universe': universe, 'models': models, 'audit': {k: v['audit'] for k, v in models.items()}}


def forecast(model, state, vector):
    x = np.array([continuation.inputs(vector)])
    result = {}
    for key, fitted in model['models'].items():
        values = {k: float(p[0]) for k, p in probabilities(fitted, x, state).items()}
        selected = fitted['audit']['choices'][state]['selected']
        result[key] = {**values, 'adaptive': values[selected]}
    return result
