"""Online combination of nested, three-outcome next-close forecasts. No in-sample votes."""
import logging
from math import exp, fsum, isclose, isfinite, sqrt
from statistics import fmean

from finscope_market_data.overnight import pool_adaptive, pool_risk

logger = logging.getLogger(__name__)
VERSION = 'overnight-pool-fusion-v1'
EXPERTS = ('balanced', *pool_adaptive.STAGES)
ARMS = ('equal', 'weighted', 'calibrated', 'guarded')
CLASSES = ('down', 'middle', 'up')
PRIOR_DAYS = 12
MAX_DAYS = 60
LEARNING_RATE = 2.
SMALL_MARGIN = .02
WIDE_RANGE = .10


def vector(row):
    return row['down'], max(0., 1 - row['up'] - row['down']), row['up']


def probabilities(v):
    return {'down': v[0], 'up': v[2]}


def votes(result):
    study = result['adaptive']
    experts = {'balanced': result['rows'], **study['scores']}
    for i, row in enumerate(result['rows']):
        code = row['code']
        peer = study['context']['peers'].get(code)
        # Missing values in a nested experiment inherit a previous probability, not another vote.
        allowed = 2 if not peer else 3 if 'flowScore' not in peer else 4
        yield code, {k: vector(experts[k][i]) for k in EXPERTS[:allowed] if k in experts}


def feedback(day, result, experts):
    labels = {code: y for code, _, y in day['rows']}
    weighted = {row['code']: row['weighted'] for row in result['fusion']['rows']}
    losses = {name: [] for name in experts}
    residuals = []
    for code, forecasts in votes(result):
        if code not in labels or set(forecasts) != set(experts):
            continue
        y = tuple(int(labels[code] == label) for label in (-1, 0, 1))
        for name, values in forecasts.items():
            losses[name].append(fsum((p - actual) ** 2 for p, actual in zip(values, y, strict=True)))
        # Calibrate the mixture as issued, never today's weights applied to yesterday's forecasts.
        residuals.append(tuple(actual - p for p, actual in zip(vector(weighted[code]), y, strict=True)))
    if len(residuals) < pool_risk.MIN_NAMES:
        return None
    return {'day': day['day'], 'target': day['target'], 'known': day['known'], 'files': day['files'],
            'regime': result['adaptive']['context']['regime'], 'count': len(residuals),
            'issued': pool_risk.digest(result['fusion']), 'loss': {k: fmean(v) for k, v in losses.items()},
            'error': [fmean(x) for x in zip(*residuals, strict=True)]}


def model_weights(history, experts):
    cumulative = {k: fsum(d['loss'][k] for d in history) for k in experts}
    best = min(cumulative.values())
    scores = {k: exp(-LEARNING_RATE * (v - best)) for k, v in cumulative.items()}
    total = fsum(scores.values())
    return {k: v / total for k, v in scores.items()}


def learn(window, result, training, issued):
    study = result['adaptive']
    experts = ['balanced', *study['scores']]
    regime = study['context']['regime']
    evidence = []
    for d in pool_risk.eligible_history(window, training):
        previous = issued.get((d['day'], d['slot']))
        if (not previous or previous['origin'] != window['origin']
                or previous['size'] != len(window['trial']['base'])):
            continue
        prior = previous['risk']
        if (prior['fusion']['version'] != VERSION or list(prior['fusion']['weights']) != experts):
            continue
        record = feedback(d, prior, experts)
        if record:
            evidence.append(record)
    evidence = sorted(evidence, key=lambda e: e['day'])[-MAX_DAYS:]
    same = [d for d in evidence if d['regime'] == regime]
    global_weights = model_weights(evidence, experts)
    local_weights = model_weights(same, experts)
    share = len(same) / (PRIOR_DAYS + len(same))
    weights = {k: (1 - share) * global_weights[k] + share * local_weights[k] for k in experts}
    # Shrink daily observed-minus-forecast rates towards zero. Preserve all three classes jointly.
    shifts = {key: fsum(d['error'][i] for d in evidence) / (PRIOR_DAYS + len(evidence))
              for i, key in enumerate(CLASSES)}
    return {'version': VERSION, 'regime': regime, 'weights': weights, 'shifts': shifts, 'days': len(evidence),
            'sameDays': len(same), 'samples': sum(d['count'] for d in evidence),
            'through': max((d['target'] for d in evidence), default=None),
            'latestRevision': max((d['known'] for d in evidence), default=None),
            'fingerprint': pool_risk.digest(evidence)}


def combine(forecasts, fit):
    weights = {k: fit['weights'][k] for k in forecasts}
    total = fsum(weights.values())
    equal = tuple(fmean(values) for values in zip(*forecasts.values(), strict=True))
    weighted = tuple(fsum(weights[k] * v[i] for k, v in forecasts.items()) / total for i in range(3))
    if len(set(weights.values())) == 1:
        weighted = equal
    adjusted = [max(0., p + fit['shifts'][key]) for key, p in zip(CLASSES, weighted, strict=True)]
    calibrated = [p / fsum(adjusted) for p in adjusted] if fit['days'] else weighted
    margins = {k: v[2] - v[0] for k, v in forecasts.items()}
    center = weighted[2] - weighted[0]
    deviation = sqrt(fsum(weights[k] * (v - center) ** 2 for k, v in margins.items()) / total)
    low, high = min(margins.values()), max(margins.values())
    flags = []
    if len(forecasts) < 3:
        flags.append('LIMITED')
    if low < 0 < high:
        flags.append('SPLIT')
    if high - low >= WIDE_RANGE:
        flags.append('WIDE')
    if abs(calibrated[2] - calibrated[0]) <= SMALL_MARGIN:
        flags.append('CLOSE')
    return {'equal': probabilities(equal), 'weighted': probabilities(weighted),
            'calibrated': probabilities(calibrated), 'models': list(forecasts),
            'range': high - low, 'deviation': deviation, 'flags': flags}


def project(window, result, fit):
    rows = [{'code': c, **combine(v, fit)} for c, v in votes(result)]
    lists = {}
    for arm in ARMS:
        # A disagreement penalty changes the ranking only, never the stated probabilities.
        def score(row):
            estimate = row['calibrated' if arm == 'guarded' else arm]
            penalty = row['deviation'] if arm == 'guarded' else 0.
            return estimate['up'] - estimate['down'] - penalty

        lists[arm] = pool_risk.ranked(window, rows, score)
    return {'rows': rows, 'lists': lists}


def attach(window, result, training, issued):
    if result.get('adaptive', {}).get('status') != 'READY':
        return
    try:
        fit = learn(window, result, training, issued)
        result['fusion'] = {**fit, **project(window, result, fit)}
    except Exception:
        logger.exception('Could not combine forecasts on %s %s', window['day'], window['cutoff'])


def remember(issued, window, result):
    if result and 'fusion' in result:
        issued[window['day'], window['cutoff']] = {'origin': window['origin'], 'size': len(window['trial']['base']),
                                                   'risk': result}


def compatible(window, result):
    fit = result['fusion']
    study = result.get('adaptive')
    if (fit['version'] != VERSION or not study or fit['regime'] != study['context']['regime']
            or not 0 <= fit['sameDays'] <= fit['days'] <= MAX_DAYS or not fit['fingerprint']
            or fit['samples'] < fit['days'] * pool_risk.MIN_NAMES):
        return False
    if fit['days']:
        if not fit['through'] or fit['through'] >= window['day'] or fit['latestRevision'] > result['latestRevision']:
            return False
    elif (fit['through'] or fit['latestRevision'] or fit['samples'] or any(fit['shifts'].values())
          or len(set(fit['weights'].values())) != 1):
        return False
    weights = fit['weights']
    if (list(weights) != ['balanced', *study['scores']] or not all(0 < w <= 1 for w in weights.values())
            or not isclose(fsum(weights.values()), 1.) or set(fit['shifts']) != set(CLASSES)
            or not all(isfinite(v) and abs(v) <= 1 for v in fit['shifts'].values())
            or abs(fsum(fit['shifts'].values())) > 1e-10):
        return False
    expected = project(window, result, fit)
    return all(fit[k] == v for k, v in expected.items())
