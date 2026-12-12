"""Compare net-return distributions and frozen rank choices on the same clock and fee profile."""
from collections import defaultdict
from statistics import fmean

from finscope_market_data.overnight import distribution_timing, return_distribution as model
from finscope_market_data.overnight.engine import TARGETS
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD
from finscope_market_data.overnight.v2_execution import simulate

ARMS = ('direction', 'expected', 'score')
LIMITS = (1, 3, 5, 6)


def losses(forecast, actual):
    errors = [actual - forecast[key] for key in ('p10', 'median', 'p90')]
    return {'mae': abs(actual - forecast['expected']),
            'profitBrier': (forecast['profit'] - (actual > 0)) ** 2,
            'lossBrier': (forecast['loss'] - (actual <= LOSS_THRESHOLD)) ** 2,
            'coverage': forecast['p10'] <= actual <= forecast['p90'],
            'pinball': fmean(max(q * e, (q - 1) * e) for q, e in zip(model.QUANTILES, errors))}


def rankings(rows, arms=ARMS):
    # Prior-only rows can still have a distribution. They never supply a fictitious direction rank.
    eligible = [r for r in rows if r['direction'] is not None]
    return {key: [r['code'] for r in sorted(eligible, key=lambda r: (-r[key], r['code']))] for key in arms}


def paired(order, outcomes, k):
    if len(order['direction']) < k:
        return None
    lists = {arm: codes[:k] for arm, codes in order.items()}
    missing = sorted(set().union(*lists.values()) - outcomes.keys())
    if missing:
        return {'lists': lists, 'missing': missing}
    metrics = {}
    for arm, codes in lists.items():
        values = [outcomes[c] for c in codes]
        metrics[arm] = {'net': fmean(values), 'profit': fmean(v > 0 for v in values),
                        'loss': fmean(v <= LOSS_THRESHOLD for v in values)}
    return {'lists': lists, 'metrics': metrics}


def review(rows, target, fits, holding):
    accepted = {(r['code'], r['reportId']): r for r in rows}
    matched = {}
    for fit in fits:
        for r in fit.get('rows', []):
            key = r['code'], r['reportId']
            if key not in accepted:
                if holding:
                    continue
                return None
            if key in matched:
                return None
            source = accepted[key]
            if r['direction'] != (None if source.get('priorOnly') else source['up']):
                return None
            matched[key] = r, fit['control']
    if not matched or (not holding and len(matched) != len(accepted)):
        return None
    order = rankings([r for r, _ in matched.values()]) if not holding else None
    outcomes, errors, records = {}, [], []
    for key, (r, prior) in matched.items():
        label = accepted[key]['labels'].get(target)
        records.append({**r, 'actual': label[1] if label else None,
                        'proxyEntry': accepted[key].get('entryPrices', {}).get(target) if label else None})
        if label:
            outcomes[r['code']] = label[1]
            errors.append({'model': losses(r, label[1]), 'prior': losses(prior, label[1])})
    result = {'records': records, 'errors': errors}
    if order:
        result['pairs'] = {str(k): paired(order, outcomes, k) for k in LIMITS}
    return result


def attach(entry, rows):
    key = entry['day'], entry['cutoff']
    study = entry['study']
    cost = rows[0]['costBps']
    values = study.get('holdingDistributions', [study.get('distribution')])
    valid = [v for v in values if model.valid(v, key, cost)]
    if not valid:
        return
    review_by_target = {}
    for target in TARGETS:
        result = review(rows, target, [v['targets'][target] for v in valid], key[1] == '15:00')
        if result:
            review_by_target[target] = result
    if review_by_target:
        entry['distributionReview'] = {'costBps': cost, 'targets': review_by_target}


def rank_summary(windows, limit):
    pairs = [w['pairs'][str(limit)] for _, w in windows if w['pairs'][str(limit)]]
    complete = [p['metrics'] for p in pairs if 'metrics' in p]
    summary = {'k': limit, 'windows': len(pairs), 'paired': len(complete)}
    if not complete:
        return summary
    for arm in ARMS:
        gaps = [m[arm]['net'] - m['direction']['net'] for m in complete]
        summary[arm] = {field: fmean(m[arm][field] for m in complete) for field in complete[0][arm]}
        summary[arm].update(wins=sum(g > 1e-12 for g in gaps),
                            withoutBest=fmean(sorted(gaps)[:-1]) if len(gaps) > 1 else None)
    return summary


def accounts(db, plans, cutoff, cost, through, methods=ARMS):
    books = []
    if not plans:
        return books
    for arm in methods:
        schedule = {day: picks[arm] for day, picks in plans.items()}
        for capital in (10_000, 100_000):
            book = simulate(db, schedule, cutoff, capital, through)
            if book:
                books.append({'cutoff': cutoff, 'method': arm, 'costBps': cost, 'windows': len(plans), **book})
    return books


def summarize(db, daily, through):
    series = defaultdict(list)
    for entry in daily:
        review_data = entry.get('distributionReview', {})
        for target, results in review_data.get('targets', {}).items():
            series[entry['cutoff'], review_data['costBps'], target].append((entry['day'], results))
    groups, books = [], []
    for (cutoff, cost, target), windows in series.items():
        days = [w['errors'] for _, w in windows if w['errors']]
        info = {'cutoff': cutoff, 'costBps': cost, 'target': target, 'windows': len(windows),
                'days': len(days), 'samples': sum(map(len, days)),
                'predictions': sum(len(w['records']) for _, w in windows),
                'start': windows[0][0], 'end': windows[-1][0], 'latest': windows[-1][1]['records']}
        if days:
            for arm in ('prior', 'model'):
                info[arm] = {key: fmean(fmean(e[arm][key] for e in day) for day in days)
                             for key in days[0][0][arm]}
        if cutoff != '15:00':
            info['ranks'] = [rank_summary(windows, k) for k in LIMITS]
            if target == '10:00':
                plans = {day: w['pairs']['3']['lists'] for day, w in windows if w['pairs']['3']}
                data = accounts(db, plans, cutoff, cost, through)
                books.extend(data)
                info['accounts'] = [{k: v for k, v in b.items() if k not in ('events', 'flags', 'curve')} for b in data]
        groups.append(info)
    timing = distribution_timing.compare(db, series, through, ARMS, LIMITS)
    return {'version': model.VERSION, 'groups': groups, 'timing': timing}, books
