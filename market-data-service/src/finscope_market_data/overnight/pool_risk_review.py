"""Outcomes never participate in forming the three equal-capacity lists."""
from collections import Counter
from statistics import fmean

from finscope_market_data.overnight import pool_risk, pool_risk_job, pool_signals


def attach(db, scans, measured, sources, through):
    inputs = pool_signals.inputs(db, scans)
    history = pool_risk.training_days(measured, inputs, sources)
    for scan, window in zip(scans, measured, strict=True):
        sample = inputs.get((scan['day'], scan['cutoff']))
        if not sample:
            window['risk'] = {'status': 'LATE_INPUT'}
            continue
        if scan['origin'] == 'FORWARD':
            result = pool_risk_job.frozen(db, scan, sample, through)
        else:
            result = pool_risk.predict(scan, sample, history)
        window['risk'] = result or {'status': 'NOT_FROZEN'}
        for row in window['rows']:
            if row['code'] in sample['rows']:
                row['signals'] = sample['rows'][row['code']]


def signal_rates(windows, field):
    """Descriptive comparison across common dates, independent of fitted model availability."""
    known, unknown, positive, pairs = 0, 0, 0, []
    for w in windows:
        arms = {True: [], False: []}
        for row in w['rows']:
            if not row['qualified'] or 'return' not in row:
                continue
            flag = row.get('signals', {}).get(field)
            if flag is None:
                unknown += 1
                continue
            known += 1
            positive += int(flag)
            arms[flag].append(pool_risk.classify(row['return']))
        if all(arms.values()):
            pairs.append(arms)
    result = {'name': field, 'known': known, 'unknown': unknown, 'positive': positive, 'days': len(pairs)}
    if pairs:
        for key, flag in (('hit', True), ('other', False)):
            result[key] = {name: fmean(fmean(x == label for x in p[flag]) for p in pairs)
                           for name, label in (('up', 1), ('down', -1))}
    return result


def errors(windows):
    daily = []
    for window in windows:
        risk = window['risk']
        realized = {r['code']: pool_risk.classify(r['return']) for r in window['rows'] if 'return' in r}
        observed = [(r, realized[r['code']]) for r in risk['rows'] if r['code'] in realized]
        if not observed:
            continue
        metrics = {'count': len(observed)}
        for name, label in (('up', 1), ('down', -1)):
            metrics[name] = fmean((row[name] - (y == label)) ** 2 for row, y in observed)
            metrics[name + 'Prior'] = fmean((risk['priors'][name] - (y == label)) ** 2 for _, y in observed)
        daily.append(metrics)
    if not daily:
        return None
    return {'days': len(daily), 'count': sum(d['count'] for d in daily),
            **{k: fmean(d[k] for d in daily) for k in ('up', 'down', 'upPrior', 'downPrior')}}


def settle(window):
    lists = window['risk']['lists']
    actual = {r['code']: r['return'] for r in window['rows'] if 'return' in r}
    required = set().union(*lists.values())
    if not required.issubset(actual):
        return None
    outcome = {c: pool_risk.classify(actual[c]) for c in required}
    base = set(lists['base'])
    result = {}
    for arm, codes in lists.items():
        added, removed = set(codes) - base, base - set(codes)
        result[arm] = {'mean': fmean(actual[c] for c in codes), 'changed': len(added),
                       'up': sum(outcome[c] == 1 for c in codes), 'down': sum(outcome[c] == -1 for c in codes),
                       'lostUp': sum(outcome[c] == 1 for c in removed),
                       'avoidedDown': sum(outcome[c] == -1 for c in removed),
                       'addedUp': sum(outcome[c] == 1 for c in added),
                       'addedDown': sum(outcome[c] == -1 for c in added)}
    return result


def comparison(windows):
    paired = [result for w in windows if (result := settle(w))]
    summary = {'paired': len(paired), 'windows': len(windows)}
    if not paired:
        return summary
    for arm in ('base', 'upOnly', 'balanced'):
        group = [p[arm] for p in paired]
        summary[arm] = {k: fmean(r[k] for r in group) if k == 'mean' else sum(r[k] for r in group)
                        for k in group[0]}
    differences = [p['balanced']['mean'] - p['base']['mean'] for p in paired]
    summary['withoutBest'] = fmean(sorted(differences)[:-1]) if len(paired) > 1 else None
    return summary


def daily(window):
    risk = window['risk']
    lists = risk['lists']
    rows = {r['code']: r for r in window['rows']}
    shown = []
    for item in risk['rows']:
        code = item['code']
        ranks = {arm: codes.index(code) + 1 for arm, codes in lists.items() if code in codes}
        if not ranks:
            continue
        row = rows[code]
        shown.append({**item, **ranks, 'name': row['name'], 'fixed': code in window['explorers'],
                      'return': row.get('return'), 'missing': row.get('missing'), 'signals': row['signals']})
    return {'day': window['day'], 'target': window['target'], 'rows': shown,
            **{key: risk[key] for key in ('asOf', 'marketAt', 'trainingDays', 'trainingThrough', 'samples')}}


def summary(windows):
    ready = [w for w in windows if w['risk']['status'] == 'READY']
    return {'version': pool_risk.VERSION, 'minimumDays': pool_risk.MIN_DAYS, 'minimumNames': pool_risk.MIN_NAMES,
            'status': dict(Counter(w['risk']['status'] for w in windows)),
            'signals': [signal_rates(windows, field) for field in pool_signals.FLAGS],
            'errors': errors(ready), 'comparison': comparison(ready),
            'days': [daily(w) for w in reversed(ready)]}
