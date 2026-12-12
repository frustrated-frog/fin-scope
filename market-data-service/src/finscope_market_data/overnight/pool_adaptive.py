"""Nested challengers on the exact features, labels and day weights of the frozen risk model."""
import logging

from finscope_market_data.overnight import pool_environment, pool_risk, pool_signals

logger = logging.getLogger(__name__)
VERSION = 'overnight-pool-environment-v1'
STAGES = ('market', 'industry', 'flow')
EMPTY = {'market': [0.] * 3, 'industry': [0.] * 3, 'flow': [0.] * 2}


def fit(window, sample, history, contexts, baseline):
    key = window['day'], window['cutoff']
    current = contexts.get(key)
    if not current:
        return {'version': VERSION, 'status': 'NO_MARKET'}
    live = {c: pool_signals.features(r) for c, r in sample['rows'].items()}
    signals = {c: pool_environment.readings(current, c, x[0]) for c, x in live.items()}
    groups, facts = [], []
    for day in history:
        context = contexts.get((day['day'], day['slot']))
        facts.append({c: pool_environment.readings(context, c, x[0]) for c, x, _ in day['rows']})
        groups.append({'rows': [(c, list(x), y) for c, x, y in day['rows']]})
    result = {'version': VERSION, 'status': 'INSUFFICIENT', 'context': current, 'coverage': {},
              'inputs': pool_risk.digest(current), 'training': pool_risk.digest([baseline['trainingFingerprint'], facts]),
              'scores': {}, 'lists': {}}
    last = baseline['rows']
    for stage in STAGES:
        days = sum(sum(stage in r for r in daily.values()) >= pool_risk.MIN_NAMES for daily in facts)
        covered = sum(stage in signal for signal in signals.values())
        result['coverage'][stage] = {'days': days, 'count': covered}
        if days < pool_risk.MIN_DAYS or not covered:
            break
        # Keep the v1 training population and equal day weights. A missing value contributes no feature.
        for group, daily in zip(groups, facts, strict=True):
            for code, vector, _ in group['rows']:
                vector.extend(daily[code].get(stage, EMPTY[stage]))
        for code, vector in live.items():
            vector.extend(signals[code].get(stage, EMPTY[stage]))
        fitted = pool_risk.probabilities(groups, live)
        scores = [row if stage in signals[row['code']] else prior
                  for row, prior in zip(fitted, last, strict=True)]
        result['scores'][stage] = scores
        result['lists'][stage] = pool_risk.plan(window, scores)['balanced']
        result['status'] = 'READY'
        last = scores
    return result


def predict(window, sample, days, contexts):
    baseline = pool_risk.predict(window, sample, days)
    if baseline['status'] == 'READY':
        try:
            history = pool_risk.eligible_history(window, days)
            baseline['adaptive'] = fit(window, sample, history, contexts, baseline)
        except Exception:
            logger.exception('Risk challenger unavailable for %s %s', window['day'], window['cutoff'])
            baseline['adaptive'] = {'version': VERSION, 'status': 'FAILED'}
    return baseline


def compatible(result, window, context):
    """Verify the optional arm independently so bad or missing inputs do not invalidate v1."""
    study = result.get('adaptive') or {}
    if study.get('version') != VERSION or study.get('status') != 'READY':
        return False
    if not context or study['context'] != context or study['inputs'] != pool_risk.digest(context):
        return False
    stages = list(study['scores'])
    if not stages or stages != list(STAGES[:len(stages)]) or set(study['lists']) != set(stages):
        return False
    last = result['rows']
    for stage in stages:
        rows = study['scores'][stage]
        coverage = study['coverage'][stage]
        if coverage['days'] < pool_risk.MIN_DAYS or coverage['days'] > result['trainingDays']:
            return False
        if len(rows) != len(last) or study['lists'][stage] != pool_risk.plan(window, rows)['balanced']:
            return False
        for row, previous in zip(rows, last, strict=True):
            if (row['code'] != previous['code'] or not 0 <= row['up'] <= 1 or not 0 <= row['down'] <= 1
                    or row['up'] + row['down'] > 1 + 1e-12):
                return False
            if stage not in pool_environment.readings(context, row['code'], 0.) and row != previous:
                return False
        last = rows
    return True
