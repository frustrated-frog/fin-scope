"""Read the quant research universe as published, keeping overnight forecasts independent."""
from datetime import datetime, timedelta
import logging
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number, slices
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.paper.classic_components import percentiles

logger = logging.getLogger(__name__)
VERSION = 'overnight-quant-ranks-v1'
FACTORS = {'relative_momentum_20': 1, 'volatility_20': -1, 'amount_ratio_20': 1}


def factor_context(directory, decision, codes, *, after_close=False):
    prior = previous_session(decision.date())
    sample = None
    if prior:
        try:
            if after_close:
                today = str(decision.date())
                sample = next(slices(directory, today, today, decision), None)
            if sample is None:
                sample = next(slices(directory, str(prior), str(prior), decision), None)
        except (OSError, ValueError, KeyError, TypeError):
            logger.exception('Could not read the previous quant research snapshot')
    context = {'version': VERSION, 'expectedPoolDay': str(prior) if prior else None,
               'poolDay': None, 'availableAt': None, 'poolSize': 0, 'stocks': {}}
    if sample is None:
        return context
    members = {r['code']: r for r in sample['rows']}
    ranks = {field: percentiles({code: sign * r['values'][field] for code, r in members.items()
                                 if r['values'][field] is not None}) for field, sign in FACTORS.items()}
    context.update(poolDay=sample['day'], availableAt=sample['availableAt'], poolSize=len(members),
                   poolFingerprint=sample['fingerprint'])
    for code in codes:
        symbol = code.split('.')[0]
        if symbol in members:
            member = members[symbol]
            context['stocks'][code] = {'values': {field: member['values'][field] for field in FACTORS},
                                       'percentiles': {field: ranks[field].get(symbol) for field in FACTORS},
                                       'industry': member['industry']}
    return context


def rank_window(context, candidates, results, origin):
    by_code = {r['instrumentCode']: r for r in results}
    rows = []
    for candidate in candidates:
        code = candidate['instrumentCode']
        result = by_code.get(code, {})
        direction = result.get('direction') or {}
        probability = number(direction.get('upProbability'))
        if (result.get('evidenceKind') != 'FORWARD' or direction.get('target') != TARGET
                or direction.get('selectedModel') in (None, 'PRIOR') or direction.get('assessmentStatus') == 'BASELINE_ONLY'
                or probability is None or not 0 <= probability <= 1):
            probability = None
        stock = context['stocks'].get(code)
        rows.append({'code': code, 'name': candidate.get('instrumentName') or code,
                     'probability': probability, 'reportId': result.get('reportId'), 'factors': stock,
                     'baseRank': None, 'quantRank': None, 'score': None, 'factorScore': None})
    eligible = sorted((r for r in rows if r['probability'] is not None), key=lambda r: (-r['probability'], r['code']))
    base_scores = percentiles({r['code']: r['probability'] for r in eligible})
    for i, row in enumerate(eligible, 1):
        base = base_scores[row['code']]
        values = list(row['factors']['percentiles'].values()) if row['factors'] else []
        if len(values) == len(FACTORS) and None not in values:
            row['factorScore'] = fmean(values)
        row.update(baseRank=i, score=base if row['factorScore'] is None else .7 * base + .3 * row['factorScore'])
    for i, row in enumerate(sorted(eligible, key=lambda r: (-r['score'], r['baseRank'])), 1):
        row['quantRank'] = i
    return {**{k: v for k, v in context.items() if k != 'stocks'}, 'origin': origin,
            'matchedCount': len(context['stocks']), 'scoredCount': sum(r['factorScore'] is not None for r in rows),
            'eligibleCount': len(eligible), 'rows': sorted(rows, key=lambda r: (r['quantRank'] or len(rows)+1, r['code']))}


def visible_window(directory, job):
    if job.get('quantFactors') is not None:
        return job['quantFactors']
    if job.get('phase') != 'PREDICT' or not job.get('results'):
        return None
    day, cutoff = job['signalDate'], job['cutoff']
    decision = datetime.fromisoformat(f'{day}T{cutoff}')
    if job['mode'] == 'AFTER_CLOSE_HOLDING' and job.get('instrumentCode'):
        started = datetime.fromisoformat(job['startedAt'])
        return factor_context(directory, started, [job['instrumentCode']], after_close=True) | {'origin': 'REPLAY'}
    if (job['key'] != f'{day}|TAIL|{cutoff}' or not job.get('snapshotAt') or not job.get('finishedAt')
            or not datetime.fromisoformat(job['snapshotAt']) < decision
            or not decision <= datetime.fromisoformat(job['finishedAt']) < decision + timedelta(minutes=5)):
        return None
    candidates = job.get('candidates', [])
    context = factor_context(directory, decision, [r['instrumentCode'] for r in candidates])
    return rank_window(context, candidates, job['results'], 'REPLAY')
