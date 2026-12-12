"""Day-balanced probabilities of a large rise, a large fall and neither on the next session."""
import hashlib
import json
from statistics import fmean

from sklearn.linear_model import LogisticRegression

from finscope_market_data.discovery.daily_matrix import local, number
from finscope_market_data.overnight.pool_signals import features, input_time

VERSION = 'overnight-pool-extremes-v1'
THRESHOLD = .03
MIN_DAYS = 8
MIN_NAMES = 18


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def classify(change):
    return 1 if change >= THRESHOLD else -1 if change <= -THRESHOLD else 0


def training_days(measured, inputs, sources):
    """First usable time is bounded by both package revisions AND the close of the target session."""
    days = []
    for window in measured:
        day, slot, target = window['day'], window['cutoff'], window['target']
        sample = inputs.get((day, slot))
        files = [sources.get(stamp, {}) for stamp in (day, target)]
        if not sample or not target or any(f.get('status') != 'AVAILABLE' for f in files):
            continue
        known = max(f['revision'] for f in files)
        labels = {r['code']: classify(r['return']) for r in window['rows'] if 'return' in r}
        rows = [(c, features(r), labels[c]) for c, r in sample['rows'].items() if c in labels]
        if len(rows) >= MIN_NAMES:
            days.append({'day': day, 'slot': slot, 'target': target, 'known': known, 'rows': rows,
                         'files': [f['sha256'] for f in files]})
    return sorted(days, key=lambda d: (d['day'], d['slot']))


def ranked(window, rows, score):
    # The exploration sample stays fixed. Only replace the original strength slots.
    explorers = window['explorers']
    candidates = [r for r in rows if r['code'] not in explorers]
    capacity = len(window['trial']['base']) - len(explorers)
    ordered = sorted(candidates, key=lambda r: (-score(r), r['code']))
    return [r['code'] for r in ordered[:capacity]] + explorers


def plan(window, rows):
    return {'base': window['trial']['base'],
            'upOnly': ranked(window, rows, lambda r: r['up']),
            'balanced': ranked(window, rows, lambda r: r['up'] - r['down'])}


def evidence(window, sample):
    return digest([window['trial']['fingerprint'], window['explorers'], sample])


def eligible_history(window, days):
    stamp = int(local(input_time(window)).timestamp()) * 1_000_000_000
    return [d for d in days if d['slot'] == window['cutoff'] and d['target'] < window['day']
            and d['known'] < stamp]


def probabilities(history, live):
    rows = [row for d in history for row in d['rows']]
    weights = [1 / len(d['rows']) for d in history for _ in d['rows']]
    model = LogisticRegression(C=1., solver='lbfgs', max_iter=300)
    model.fit([r[1] for r in rows], [r[2] for r in rows], sample_weight=weights)
    predictions = model.predict_proba(list(live.values()))
    return [{'code': code, 'down': float(p[0]), 'up': float(p[2])}
            for code, p in zip(live, predictions, strict=True)]


def predict(window, sample, days):
    """No outcomes from the forecast window or its still-open predecessor enter the fit."""
    history = eligible_history(window, days)
    rows = [row for d in history for row in d['rows']]
    info = {'version': VERSION, 'asOf': sample['asOf'], 'inputs': evidence(window, sample),
            'trainingDays': len(history), 'samples': len(rows)}
    if len(history) < MIN_DAYS or {r[2] for r in rows} != {-1, 0, 1}:
        return {**info, 'status': 'INSUFFICIENT'}
    scored = probabilities(history, {code: features(r) for code, r in sample['rows'].items()})
    priors = {name: fmean(fmean(r[2] == label for r in d['rows']) for d in history)
              for name, label in (('up', 1), ('down', -1))}
    return {**info, 'status': 'READY', 'trainingThrough': max(d['target'] for d in history),
            'latestRevision': max(d['known'] for d in history), 'trainingFingerprint': digest(history),
            'marketAt': sample['marketAt'], 'priors': priors, 'rows': scored, 'lists': plan(window, scored)}


def compatible(result, window, sample):
    if (result['version'] != VERSION or result['asOf'] != sample['asOf']
            or result['inputs'] != evidence(window, sample)):
        return False
    if result['status'] == 'INSUFFICIENT':
        return True
    if (result['status'] != 'READY' or result['trainingDays'] < MIN_DAYS or not result['trainingFingerprint']
            or result['trainingThrough'] >= window['day']
            or result['latestRevision'] >= int(local(input_time(window)).timestamp()) * 1_000_000_000):
        return False
    rows = result['rows']
    if [r['code'] for r in rows] != list(sample['rows']):
        return False
    for row in [result['priors'], *rows]:
        if (any(number(row[k]) is None or not 0 <= row[k] <= 1 for k in ('up', 'down'))
                or row['up'] + row['down'] > 1 + 1e-12):
            return False
    return result['lists'] == plan(window, rows)
