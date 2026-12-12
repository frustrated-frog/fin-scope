"""Outcomes never participate in forming the three equal-capacity lists."""
from collections import Counter
from statistics import fmean

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import (
    pool_adaptive, pool_environment, pool_fusion, pool_risk, pool_risk_job, pool_signals, pool_trial,
)


def attach(db, scans, measured, sources, through):
    inputs, contexts = pool_environment.inputs(db, scans, through)
    history = pool_risk.training_days(measured, inputs, sources)
    issued = {}
    for scan, window in zip(scans, measured, strict=True):
        sample = inputs.get((scan['day'], scan['cutoff']))
        if not sample:
            window['risk'] = {'status': 'LATE_INPUT'}
            continue
        if scan['origin'] == 'FORWARD':
            result = pool_risk_job.frozen(db, scan, sample, through, contexts.get((scan['day'], scan['cutoff'])))
        else:
            result = pool_adaptive.predict(scan, sample, history, contexts)
            pool_fusion.attach(scan, result, history, issued)
            pool_fusion.remember(issued, scan, result)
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


def errors(windows, stage=None):
    daily = []
    for window in windows:
        risk = window['risk']
        realized = {r['code']: pool_risk.classify(r['return']) for r in window['rows'] if 'return' in r}
        predictions = risk['rows'] if not stage else risk['adaptive']['scores'][stage]
        observed = [(r, realized[r['code']]) for r in predictions if r['code'] in realized]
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


def settle(window, lists=None):
    if lists is None:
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
    day = {'day': window['day'], 'target': window['target'], 'rows': shown,
           **{key: risk[key] for key in ('asOf', 'marketAt', 'trainingDays', 'trainingThrough', 'samples')}}
    study = risk.get('adaptive', {})
    if study.get('status') == 'READY':
        day['adaptive'] = adaptive_day(study, window, rows)
    return day


def adaptive_day(study, window, rows):
    context = study['context']
    risk = window['risk']
    arms = {'balanced': risk['lists']['balanced'], **study['lists']}
    scores = {'balanced': risk['rows'], **study['scores']}
    selected = {}
    for arm, roster in arms.items():
        by_code = {r['code']: r for r in scores[arm]}
        for rank, code in enumerate(roster, 1):
            source = rows[code]
            if code not in selected:
                selected[code] = {'code': code, 'name': source['name'], 'fixed': code in window['explorers'],
                                  'return': source.get('return'), 'missing': source.get('missing'),
                                  'peer': context['peers'].get(code), 'estimates': {}}
            item = by_code[code]
            selected[code]['estimates'][arm] = {'rank': rank, 'up': item['up'], 'down': item['down']}
    return {**{k: v for k, v in context.items() if k != 'peers'}, 'coverage': study['coverage'],
            'rows': list(selected.values()), 'stages': list(arms)}


def adaptive_group(windows, regime):
    paired = []
    for w in windows:
        risk = w['risk']
        outcome = settle(w, {'base': risk['lists']['balanced'], **risk['adaptive']['lists']})
        if outcome:
            paired.append(outcome)
    result = {'regime': regime, 'windows': len(windows), 'paired': len(paired), 'arms': {},
              'importedLater': sum(w['risk']['adaptive']['context']['flowReceivedAt'] > w['risk']['asOf']
                                   for w in windows)}
    for name in ('balanced', *pool_adaptive.STAGES):
        key = 'base' if name == 'balanced' else name
        metrics = errors(windows, None if key == 'base' else key)
        arm = {}
        if metrics:
            result.update(count=metrics['count'], evaluated=metrics['days'])
            arm.update(upBrier=metrics['up'], downBrier=metrics['down'])
        if paired:
            values = [p[key] for p in paired]
            arm.update({k: fmean(r[k] for r in values) if k == 'mean' else sum(r[k] for r in values)
                        for k in values[0]})
            differences = sorted(p[key]['mean'] - p['base']['mean'] for p in paired)
            arm['withoutBest'] = fmean(differences[:-1]) if len(differences) > 1 else None
        result['arms'][name] = arm
    return result


def adaptive_summary(ready):
    # Only compare a complete ladder. Partial forecasts stay visible in the daily audit.
    full = [w for w in ready if 'flow' in w['risk'].get('adaptive', {}).get('lists', {})]
    groups = [adaptive_group(full, 'ALL')]
    for regime in ('BROAD_UP', 'MIXED', 'BROAD_DOWN'):
        subset = [w for w in full if w['risk']['adaptive']['context']['regime'] == regime]
        if subset:
            groups.append(adaptive_group(subset, regime))
    return {'version': pool_adaptive.VERSION, 'groups': groups, 'incomplete': len(ready) - len(full)}


def summary(windows):
    ready = [w for w in windows if w['risk']['status'] == 'READY']
    return {'version': pool_risk.VERSION, 'minimumDays': pool_risk.MIN_DAYS, 'minimumNames': pool_risk.MIN_NAMES,
            'status': dict(Counter(w['risk']['status'] for w in windows)),
            'signals': [signal_rates(windows, field) for field in pool_signals.FLAGS],
            'errors': errors(ready), 'comparison': comparison(ready), 'adaptive': adaptive_summary(ready),
            'days': [daily(w) for w in reversed(ready)]}


def today(store, scan, through):
    """Expose only a completed, verified forecast. No price outcomes or model fitting on the live path."""
    day, slot = scan['signalDate'], scan['cutoff']
    if (day != str(through.date()) or not scan.get('poolTrial') or slot not in ('14:30', '14:45')
            or not store.job(pool_risk_job.job_key(day, slot))):
        return None
    window = pool_trial.read_window(scan, day, slot, through)
    if not window:
        return None
    windows = [window]
    if slot == '14:45':
        earlier = store.job(f'{day}|SCAN|14:30')
        if earlier:
            first = pool_trial.read_window(earlier, day, '14:30', through)
            if first:
                windows.append(first)
    with store.store.connect() as db:
        samples, contexts = pool_environment.inputs(db, windows, through)
        sample = samples.get((day, slot))
        if not sample:
            return None
        risk = pool_risk_job.frozen(db, window, sample, through, contexts.get((day, slot)))
    if not risk or risk['status'] != 'READY':
        return None
    rows = [{'code': c, 'name': window['rows'][c].get('instrumentName') or c, 'signals': signals,
             'missing': 'PENDING'} for c, signals in sample['rows'].items()]
    target = next_session(through.date())
    return daily({**window, 'target': str(target) if target else None, 'rows': rows, 'risk': risk})
