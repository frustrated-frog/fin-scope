"""Paired checks on the original tail candidates and holdings, separate from weekly panel diagnostics."""
from collections import defaultdict
from statistics import fmean

from finscope_market_data.overnight import continuation_evidence, regime_evidence, regime_model
from finscope_market_data.overnight.distribution_review import paired
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD
from finscope_market_data.overnight.v2_evidence import DIRECTION


def top_three(rows, estimates):
    # Keep the original slots of unverified candidates. Never fill a missing outcome with another security.
    pool = sorted([r for r in rows if not r.get('priorOnly')], key=lambda r: (-r['up'], r['code']))
    scores = {r['code']: estimates[r['reportId']]['up'] for r in pool if 'up' in estimates[r['reportId']]}
    if len(scores) < 3 or len(pool) <= 3:
        return None
    order = {'direction': [r['code'] for r in pool]}
    for arm in ('long', 'adaptive'):
        ranked = iter(sorted(scores, key=lambda code: (-scores[code][arm], code)))
        order[arm] = [next(ranked) if code in scores else code for code in order['direction']]
    outcomes = {r['code']: r['labels']['10:00'][1] for r in pool if '10:00' in r['labels']}
    return paired(order, outcomes, 3)


def attach(entry, rows):
    key = entry['day'], entry['cutoff']
    cost = rows[0]['costBps']
    entry['regimeCoverage'] = {'costBps': cost, 'total': len(rows)}
    study = entry['study']
    values = study.get('holdingRegimes', [study.get('regime')])
    holding = key[1] == '15:00'
    accepted = {r['reportId']: r for r in rows}
    estimates = {}
    market, release = None, None
    for value in values:
        if not value:
            continue
        if (not continuation_evidence.compatible(value, key, cost, regime_model.VERSION)
                or not regime_evidence.valid(value, key)):
            raise ValueError('Invalid weekly forecast evidence')
        for item in value['rows']:
            identifier = item['reportId']
            if identifier not in accepted and holding:
                continue
            if (identifier not in accepted or identifier in estimates
                    or accepted[identifier]['code'] != item['code']):
                raise ValueError('Weekly forecast cohort mismatch')
            if release and any(release[k] != value[k] for k in ('artifactId', 'audit', 'universe')):
                raise ValueError('Different weekly releases in one window')
            if market and value['market'] and value['market'] != market:
                raise ValueError('Different market states in one window')
            release = value
            market = market or value['market']
            estimates[identifier] = item
    if not estimates:
        return
    if not holding and estimates.keys() != accepted.keys():
        raise ValueError('Incomplete weekly cohort')
    distribution = entry.get('distributionReview', {}).get('targets', {}).get('10:00', {})
    baseline = {(r['reportId'], r['code']): r['loss'] for r in distribution.get('records', [])}
    review = {'day': key[0], 'market': market, 'audit': release['audit'], 'createdAt': release['createdAt'],
              'up': [], 'loss': [], 'verified': sum('missing' not in r for r in estimates.values())}
    for identifier, item in estimates.items():
        row = accepted[identifier]
        for target, label, reference in [('up', DIRECTION, row['up']),
                                         ('loss', '10:00', baseline.get((identifier, row['code'])))]:
            if target not in item or reference is None or label not in row['labels']:
                continue
            y = row['labels'][label][1]
            review[target].append({'code': row['code'], 'original': reference, **item[target],
                                   'actual': int(y <= LOSS_THRESHOLD) if target == 'loss' else y})
    if not holding:
        review['top'] = top_three(rows, estimates)
    entry['regimeReview'] = review


def metrics(windows, target):
    matched = [w for w in windows if w[target]]
    days = [w[target] for w in matched]
    selected = [w['audit'][target]['choices'][w['market']['regime']]['selected'] for w in matched]
    result = {'days': len(days), 'samples': sum(map(len, days)), 'switched': sum(s != 'long' for s in selected)}
    if days:
        result['brier'] = {key: fmean(fmean((r[key] - r['actual']) ** 2 for r in day) for day in days)
                           for key in ('original', *regime_model.ARMS, 'adaptive')}
        for key in ('actual', 'adaptive'):
            result[key] = fmean(fmean(r[key] for r in day) for day in days)
    return result


def top_summary(windows):
    attempts = [w['top'] for w in windows if w.get('top')]
    filled = [w['metrics'] for w in attempts if 'metrics' in w]
    result = {'windows': len(attempts), 'days': len(filled)}
    if filled:
        result.update({key: fmean(w[key]['net'] for w in filled) for key in ('direction', 'long', 'adaptive')})
        gaps = [w['adaptive']['net'] - w['direction']['net'] for w in filled]
        result.update(betterDays=sum(g > 0 for g in gaps),
                      withoutBest=(sum(gaps) - max(gaps)) / (len(gaps) - 1) if len(gaps) > 1 else None)
    return result


def summarize(daily):
    groups = defaultdict(list)
    for entry in daily:
        if 'regimeCoverage' in entry:
            groups[entry['cutoff'], entry['regimeCoverage']['costBps']].append(entry)
    result = []
    for (cutoff, cost), entries in sorted(groups.items()):
        windows = [e['regimeReview'] for e in entries if 'regimeReview' in e]
        if not windows:
            continue
        info = {'cutoff': cutoff, 'costBps': cost, 'windows': len(entries), 'covered': len(windows),
                'total': sum(e['regimeCoverage']['total'] for e in entries),
                'verified': sum(w['verified'] for w in windows), 'start': windows[0]['day'], 'end': windows[-1]['day'],
                'available': sum(e['regimeCoverage']['total'] for e in entries if 'regimeReview' in e),
                'audit': windows[-1]['audit'], 'createdAt': windows[-1]['createdAt'], 'groups': []}
        for state in ('ALL', *regime_model.STATES):
            subset = [w for w in windows if w['market'] and (state == 'ALL' or w['market']['regime'] == state)]
            info['groups'].append({'regime': state, 'up': metrics(subset, 'up'), 'loss': metrics(subset, 'loss')})
        if cutoff != '15:00':
            info['top'] = top_summary(windows)
        result.append(info)
    return {'version': regime_model.VERSION, 'profiles': result}
