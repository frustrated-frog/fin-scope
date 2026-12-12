"""Freeze a separate next-session loss classifier and a single-change challenger."""
from datetime import datetime
from statistics import median

import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import return_distribution
from finscope_market_data.overnight.distribution_review import rankings
from finscope_market_data.overnight.environment import LANES
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD

VERSION = 'overnight-loss-guard-v1'
TARGET = '10:00'
SIZE = 3
METHODS = ('direction', 'score', 'distributionSwap', 'directSwap')


def inputs(row):
    """Only inputs observed at the decision. Fixed scales avoid future normalization."""
    tape = row.get('tape') or {}
    market = row.get('market') or {}
    industry = row.get('industry') or {}
    direction = None if row.get('priorOnly') else row['up']
    forecast = row.get('forecasts', {}).get(TARGET, {}).get('JOINT')
    values = [(direction, .5, .15), (row.get('downside'), .2, .2), (forecast, 0., .02),
              (market.get('relative'), 0., .05), (market.get('drawdown'), -.02, .03),
              (tape.get('breadth'), .5, .3), (industry.get('relative'), 0., .05)]
    x = [0. if number(v) is None else max(-2., min(2., (v - center) / scale))
         for v, center, scale in values]
    return [*x, int(row['code'].startswith('3')), *[int(row.get('lane') == lane) for lane in LANES]]


def change_one(ordered, risk, prior):
    # Strict cutoffs never split ties. Choose a substitute in the original direction order.
    values = [risk[c] for c in ordered]
    high = max(prior, float(np.quantile(values, .75)))
    low = min(prior, median(values))
    chosen = ordered[:SIZE]
    worst = max(reversed(chosen), key=risk.get)
    replacement = next((code for code in ordered[SIZE:] if risk[code] < low), None)
    if risk[worst] > high and replacement:
        chosen.remove(worst)
        chosen.append(replacement)
    return chosen


def plan(rows, prior):
    order = rankings(rows, ('direction', 'score'))
    direction = order['direction']
    if len(direction) < SIZE:
        return None
    result = {'direction': direction[:SIZE], 'score': order['score'][:SIZE]}
    for arm, field in (('distributionSwap', 'loss'), ('directSwap', 'direct')):
        result[arm] = change_one(direction, {r['code']: r[field] for r in rows}, prior)
    return result


def predict(groups, live, distribution, minimum):
    fit = distribution['targets'][TARGET]
    evidence = [[(r['reportId'], inputs(r), y <= LOSS_THRESHOLD, at) for r, y, at in group] for group in groups]
    study = {'version': VERSION, 'target': TARGET, 'asOf': distribution['asOf'], 'costBps': distribution['costBps'],
             'distributionFingerprint': distribution['fingerprint'], 'trainingFingerprint': return_distribution.digest(evidence),
             'days': len(groups), 'samples': sum(map(len, groups)), 'minimumDays': minimum, 'through': fit['through']}
    if len(groups) < minimum or not fit.get('rows'):
        return {**study, 'status': 'INSUFFICIENT'}
    train = [r for group in evidence for r in group]
    labels = [int(r[2]) for r in train]
    if len(set(labels)) < 2:
        return {**study, 'status': 'ONE_CLASS'}
    # One vote per session. Use the same observations and fees as the distribution comparator.
    weights = [1 / len(group) for group in groups for _ in group]
    model = LogisticRegression(C=1., solver='lbfgs', max_iter=300)
    model.fit([r[1] for r in train], labels, sample_weight=weights)
    probabilities = model.predict_proba([inputs(r) for r in live])[:, 1]
    original = {(r['code'], r['reportId']): r for r in fit['rows']}
    rows = []
    for row, probability in zip(live, probabilities, strict=True):
        forecast = original[row['code'], row['reportId']]
        rows.append({**{k: forecast[k] for k in ('code', 'reportId', 'direction', 'score', 'loss')},
                     'direct': float(probability), 'lane': row.get('lane')})
    prior = fit['control']['loss']
    study.update(status='READY', prior=prior, rows=rows)
    if datetime.fromisoformat(study['asOf']).strftime('%H:%M') != '15:00':
        study['lists'] = plan(rows, prior)
    return {**study, 'fingerprint': return_distribution.digest(study)}


def valid(guard, distribution, key, cost):
    if not guard or guard.get('status') != 'READY' or not return_distribution.valid(distribution, key, cost):
        return False
    try:
        fit = distribution['targets'][TARGET]
        if (guard['version'] != VERSION or guard['target'] != TARGET or guard['costBps'] != cost
                or guard['asOf'] != distribution['asOf'] or guard['distributionFingerprint'] != distribution['fingerprint']
                or guard['fingerprint'] != return_distribution.digest({k: v for k, v in guard.items() if k != 'fingerprint'})
                or guard['days'] < fit['minimumDays'] or guard['prior'] != fit['control']['loss']
                or any(guard[k] != fit[k] for k in ('days', 'samples', 'through', 'minimumDays'))):
            return False
        forecasts = {r['code']: r for r in fit['rows']}
        rows = guard['rows']
        if len(rows) != len(forecasts) or {r['code'] for r in rows} != forecasts.keys():
            return False
        for r in rows:
            if (number(r['direct']) is None or not 0 <= r['direct'] <= 1
                    or any(r[k] != forecasts[r['code']][k] for k in ('reportId', 'direction', 'score', 'loss'))):
                return False
        return 'lists' not in guard if key[1] == '15:00' else guard['lists'] == plan(rows, guard['prior'])
    except (TypeError, KeyError, ValueError, AttributeError):
        return False
