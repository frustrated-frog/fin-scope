"""Same-window diagnostics for the existing sorts. No winning method is selected here."""
from collections import defaultdict
from datetime import datetime
from itertools import combinations
from math import comb, prod
from statistics import fmean
from zoneinfo import ZoneInfo

import numpy as np
from scipy.stats import rankdata

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import continuation_evidence, environment, quant_factors, scan_path, staged_forecast
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD
from finscope_market_data.overnight.tail_selection import MIN_PEERS, TARGET

SIZE = 3
PERMUTATIONS = 20_000
SIMULATION_SEED = 42


def signal(rows, field, cohort, *, descending=True):
    """Complete, non-constant, same-report estimates only. Never interpret code order as skill."""
    by_code = {}
    for row in rows or []:
        if not isinstance(row, dict) or not row.get('code'):
            return None
        code = row['code']
        if code not in cohort:
            continue
        value = number(row.get(field))
        if code in by_code or row.get('reportId') != cohort[code] or row.get('fallback') or value is None:
            return None
        by_code[code] = round(value if descending else -value, 8)
    if by_code.keys() != cohort.keys() or len(set(by_code.values())) < 2:
        return None
    return by_code


def add_factors(job, original):
    """The factor overlay intentionally retains the direction score for uncovered stocks."""
    factors = job.get('quantFactors') or {}
    if (not original or factors.get('origin') != 'FORWARD' or factors.get('version') != quant_factors.VERSION
            or not factors.get('poolFingerprint') or not factors.get('availableAt')
            or factors.get('poolDay') != factors.get('expectedPoolDay')):
        return
    market = ZoneInfo('Asia/Shanghai')
    decision = datetime.fromisoformat(job['signalDate'] + 'T' + job['cutoff']).replace(tzinfo=market)
    try:
        available = datetime.fromisoformat(factors['availableAt'])
    except (TypeError, ValueError):
        return
    if available.tzinfo is None or available >= decision or not factors.get('poolDay') or factors['poolDay'] >= job['signalDate']:
        return
    frozen = factors.get('rows') or []
    if any(not isinstance(r, dict) or not r.get('code') for r in frozen):
        return
    values = {(r['code'], r.get('reportId')): r for r in frozen}
    if len(values) != len(frozen):
        return
    rows = [values.get((r['code'], r['reportId'])) for r in original]
    if (not any(r and number(r.get('factorScore')) is not None for r in rows)
            or any(not r or number(r.get('score')) is None or number(r.get('probability')) is None for r in rows)):
        return
    scores = [(r['score'], r['probability']) for r in rows]
    ranks = {value: i for i, value in enumerate(sorted(set(scores), reverse=True), 1)}
    for raw, value in zip(original, scores, strict=True):
        raw['factorRank'] = ranks[value]


def staged_signal(staged, cohort, decision):
    """A 10:00 forecast uses both the opening gap and the change since the open."""
    if not isinstance(staged, dict) or staged.get('version') != staged_forecast.VERSION:
        return None
    try:
        targets = staged['targets']
        if any(not targets[t]['fingerprint'] or datetime.fromisoformat(targets[t]['through']) >= decision
               for t in ('OPEN', TARGET)):
            return None
        if staged.get('marketThrough') and datetime.fromisoformat(staged['marketThrough']) > decision:
            return None
        return signal(targets[TARGET].get('rows'), 'expected', cohort)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def common_sources(live, selected):
    """Hold both original forecast sources and the candidate set fixed before settlement."""
    estimates = []
    for row in live:
        forecasts = row['forecasts'].get(TARGET, {})
        if all(number(forecasts.get(name)) is not None for name in ('JOINT', 'DAILY_MINUTE')):
            estimates.append({'code': row['code'], 'reportId': row['reportId'],
                              'JOINT': forecasts['JOINT'], 'DAILY_MINUTE': forecasts['DAILY_MINUTE']})
    cohort = {r['code']: r['reportId'] for r in estimates}
    if len(cohort) < MIN_PEERS or len(cohort) != len(estimates):
        return {}
    return {'cohort': list(cohort), 'signals': {
        'JOINT': signal(estimates, 'JOINT', cohort),
        'DAILY_MINUTE': signal(estimates, 'DAILY_MINUTE', cohort),
        'selected': signal(selected, 'rank', cohort, descending=False)}}


def inputs(study, original, live):
    cohort = {r['code']: r['reportId'] for r in original}
    if len(cohort) < MIN_PEERS or len(cohort) != len(original):
        return {}
    decision = datetime.fromisoformat(study['asOf'])
    key = str(decision.date()), decision.strftime('%H:%M')
    cost = study['costBps']
    selected = study['selection']['rows']
    net = study['targets'][TARGET]['rows']
    dist = study['distribution']['targets'][TARGET]['rows']
    candidates = {
        'original': signal(original, 'expected', cohort),
        'selected': signal(selected, 'rank', cohort, descending=False),
        'v2': signal(net, 'score', cohort),
        'expected': signal(net, 'expected', cohort),
        'profit': signal(dist, 'profit', cohort),
        'distribution': signal(dist, 'expected', cohort),
        'adjusted': signal(dist, 'score', cohort),
        'direction': signal(dist, 'direction', cohort),
        'factors': signal(original, 'factorRank', cohort, descending=False),
        'risk': signal(net, 'riskScore', cohort),
    }
    candidates['staged'] = staged_signal(study.get('staged'), cohort, decision)
    context = study.get('environment')
    candidates['environment'] = (signal(context['ranking'], 'score', cohort)
                                 if environment.valid(context, key, cost) and environment.ranking_matches(context, live)
                                 else None)
    extra = study.get('continuation')
    candidates['continuation'] = (signal(extra.get('ranking', []), 'score', cohort)
                                  if extra and continuation_evidence.compatible(extra, key, cost) else None)
    path = study.get('scanPath')
    if key[1] == scan_path.CUTOFF:
        candidates['path'] = (signal(path[scan_path.METHOD]['ranking'], 'score', cohort)
                              if scan_path.compatible(path, decision, live, cost) else None)
    return {'cohort': list(cohort), 'signals': candidates}


def random_range(populations):
    """Central 90% range for independent, uniformly sampled sets of three per date, without replacement."""
    # Integer counts avoid rounding at exact quantile boundaries, even across many dates.
    counts = np.array([1], dtype=object)
    for n, positives in populations:
        day = [comb(positives, k) * comb(n - positives, SIZE - k) for k in range(SIZE + 1)]
        counts = np.convolve(counts, np.array(day, dtype=object))
    cumulative = counts.cumsum()
    lo, hi = np.searchsorted(cumulative * 20, [cumulative[-1], 19 * cumulative[-1]])
    return {'low': float(lo / (len(populations) * SIZE)), 'high': float(hi / (len(populations) * SIZE))}


def top_weights(values):
    boundary = np.sort(values)[-SIZE]
    better, tied = values > boundary, values == boundary
    return (better + tied * ((SIZE - better.sum()) / tied.sum())) / SIZE


def best_of_many(fits, populations, methods):
    """Compare the best observed method to the best under a shared within-day label shuffle.

    Each draw keeps the number of profitable stocks on each date. The same shuffled labels
    apply to every frozen list, so identical lists get no extra chances and ties keep their weight.
    """
    count = prod(comb(size, hits) for size, hits in populations)
    exact = count <= PERMUTATIONS
    draws = count if exact else PERMUTATIONS
    rng = np.random.default_rng(SIMULATION_SEED)
    scores = np.zeros((1 if exact else draws, len(methods)))
    schedules = []
    for fit, (size, hits) in zip(fits, populations, strict=True):
        codes = sorted(fit['cohort'])
        weights = np.array([top_weights(np.array([fit['signals'][m['method']][code] for code in codes]))
                            for m in methods])
        schedules.append(weights)
        if exact:
            labels = np.zeros((comb(size, hits), size))
            for index, profitable in enumerate(combinations(range(size), hits)):
                labels[index, list(profitable)] = 1.
            day = labels @ weights.T
            scores = (scores[:, None, :] + day[None, :, :]).reshape(-1, len(methods))
        else:
            labels = rng.permuted(np.broadcast_to(np.arange(size) < hits, (draws, size)), axis=1)
            scores += np.einsum('di,mi->dm', labels, weights)
    observed = max(m['profit'] for m in methods)
    at_least = int(np.count_nonzero(scores.max(axis=1) / len(fits) >= observed - 1e-12))
    distinct = len(np.unique(np.concatenate(schedules, axis=1), axis=0))
    return {'observed': observed, 'methods': len(methods), 'distinct': distinct, 'exact': exact,
            'draws': draws, 'atLeast': at_least, 'seed': None if exact else SIMULATION_SEED}


def measure(weights, net):
    return {'profit': float(weights @ (net > 0)), 'net': float(weights @ net),
            'loss': float(weights @ (net <= LOSS_THRESHOLD))}


def evaluate_day(fit, outcomes):
    net = np.array([outcomes[c] for c in fit['cohort']])
    measures = {'pool': measure(np.full(len(net), 1. / len(net)), net)}
    y = rankdata(net)
    for method, scores in fit['signals'].items():
        if not scores:
            continue
        x = np.array([scores[c] for c in fit['cohort']])
        weights = top_weights(x)
        row = measure(weights, net)
        row['ic'] = float(np.corrcoef(rankdata(x), y)[0, 1]) if np.ptp(y) > 0 else None
        row['tied'] = int(np.count_nonzero(weights) > SIZE)
        measures[method] = row
    return measures


def summarize(windows, field='benchmark'):
    dates, populations, fits = [], [], []
    stats, methods = defaultdict(list), {}
    for window in windows:
        fit = window.get(field)
        if not fit:
            continue
        methods.update(dict.fromkeys(fit['signals']))
        outcomes = {r['code']: r['actual'] for r in window['records'] if r['actual'] is not None}
        if not set(fit['cohort']).issubset(outcomes):
            continue
        dates.append(window['day'])
        fits.append(fit)
        populations.append((len(fit['cohort']), sum(outcomes[code] > 0 for code in fit['cohort'])))
        for method, metrics in evaluate_day(fit, outcomes).items():
            stats[method].append(metrics)
    report = {'dates': dates, 'windows': len(windows), 'samples': sum(n for n, _ in populations),
              'methods': [], 'unavailable': []}
    if not dates:
        return report
    report['random'] = random_range(populations)
    for method in ('pool', *methods):
        rows = stats[method]
        if len(rows) < len(dates):
            report['unavailable'].append({'method': method, 'available': len(rows)})
            continue
        row = {k: fmean(r[k] for r in rows) for k in ('profit', 'net', 'loss')}
        valid_ic = [r['ic'] for r in rows if r.get('ic') is not None]
        row.update(method=method, ic=fmean(valid_ic) if valid_ic else None, icDays=len(valid_ic),
                   tied=sum(r.get('tied', 0) for r in rows))
        report['methods'].append(row)
    contenders = [r for r in report['methods'] if r['method'] != 'pool']
    if len(contenders) > 1:
        report['bestOfMany'] = best_of_many(fits, populations, contenders)
    return report
