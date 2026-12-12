"""Score only the lists frozen before outcomes. Keep classification and list coverage separate."""
from collections import defaultdict
from statistics import fmean

from finscope_market_data.overnight import loss_guard
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD
from finscope_market_data.overnight.distribution_review import accounts

SEVERE = -.05


def attach(entry):
    review = entry.get('distributionReview', {})
    priced = review.get('targets', {}).get(loss_guard.TARGET)
    if not priced:
        return
    study = entry['study']
    key = entry['day'], entry['cutoff']
    holding = key[1] == '15:00'
    candidates = study.get('holdingLossGuards', [(study.get('lossGuard'), study.get('distribution'))])
    accepted = {(r['code'], r['reportId']): r['actual'] for r in priced['records']}
    records = {}
    lists = None
    for guard, distribution in candidates:
        if not guard or guard.get('status') != 'READY':
            continue
        if not loss_guard.valid(guard, distribution, key, review['costBps']):
            entry['lossGuardError'] = 'INVALID_EVIDENCE'
            continue
        for row in guard['rows']:
            identity = row['code'], row['reportId']
            if identity not in accepted and holding:
                continue
            if identity not in accepted or identity in records:
                entry['lossGuardError'] = 'COHORT_MISMATCH'
                return
            records[identity] = {**row, 'prior': guard['prior'], 'actual': accepted[identity]}
        if not holding:
            lists = guard.get('lists')
    if not records:
        return
    if not holding and records.keys() != accepted.keys():
        entry['lossGuardError'] = 'COHORT_MISMATCH'
        return
    result = {'day': key[0], 'records': list(records.values())}
    if lists:
        result['lists'] = lists
        observed = {r['code']: r['actual'] for r in records.values() if r['actual'] is not None}
        result['missing'] = sorted(set().union(*lists.values()) - observed.keys())
    entry['lossReview'] = result


def classification(windows):
    """Daily weighting for error and rates. Counts and coverage include partially settled dates."""
    days = [[r for r in w['records'] if r['actual'] is not None] for w in windows]
    days = [d for d in days if d]
    info = {'days': len(days), 'samples': sum(map(len, days)),
            'predictions': sum(len(w['records']) for w in windows)}
    if not days:
        return info
    errors = {}
    for model in ('prior', 'loss', 'direct'):
        errors[model] = fmean(fmean((r[model] - (r['actual'] <= LOSS_THRESHOLD)) ** 2 for r in d) for d in days)
    info.update(brier=errors, actual=fmean(fmean(r['actual'] <= LOSS_THRESHOLD for r in d) for d in days))
    return info


def buckets(windows, holding):
    groups = defaultdict(list)
    for day in windows:
        for r in day['records']:
            flag = 'ABOVE' if r['direct'] > r['prior'] else 'OTHER'
            groups['risk', flag].append(r)
            if not holding:
                groups['lane', r['lane'] or 'UNKNOWN'].append(r)
    result = []
    for (kind, name), rows in sorted(groups.items()):
        settled = [r for r in rows if r['actual'] is not None]
        group = {'kind': kind, 'name': name, 'total': len(rows), 'count': len(settled)}
        if settled:
            group.update(direct=fmean(r['direct'] for r in settled), loss=fmean(r['loss'] for r in settled),
                         losses=sum(r['actual'] <= LOSS_THRESHOLD for r in settled),
                         severe=sum(r['actual'] <= SEVERE for r in settled),
                         positive=sum(r['actual'] > 0 for r in settled), net=fmean(r['actual'] for r in settled))
        result.append(group)
    return result


def paired_sources(windows):
    """Match sources by day before averaging. Require prices for every member of both cohorts."""
    baseline = 'BROAD_RESEARCH'
    comparisons = []
    for name in ('MOMENTUM', 'PRICE_STRENGTH'):
        shared = []
        for window in windows:
            lanes = [[r['actual'] for r in window['records'] if r['lane'] == lane] for lane in (name, baseline)]
            if all(lanes):
                shared.append(lanes)
        if not shared:
            continue
        complete = [(a, b) for a, b in shared if None not in a and None not in b]
        result = {'name': name, 'baseline': baseline, 'windows': len(shared), 'paired': len(complete)}
        if complete:
            gaps = [fmean(a) - fmean(b) for a, b in complete]
            result.update(net=fmean(fmean(a) for a, _ in complete),
                          base=fmean(fmean(b) for _, b in complete),
                          wins=sum(g > 1e-12 for g in gaps),
                          severeGap=fmean(fmean(x <= SEVERE for x in a) - fmean(x <= SEVERE for x in b)
                                          for a, b in complete),
                          withoutBest=fmean(sorted(gaps)[:-1]) if len(gaps) > 1 else None)
        comparisons.append(result)
    return comparisons


def paired_day(window):
    lists = window['lists']
    codes = set().union(*lists.values())
    values = {r['code']: r for r in window['records'] if r['code'] in codes}
    nets = {arm: fmean(values[c]['actual'] for c in picks) for arm, picks in lists.items()}
    return {'day': window['day'], 'lists': lists, 'net': nets, 'rows': values}


def summary_arm(days, arm):
    gaps = [d['net'][arm] - d['net']['direction'] for d in days]
    outcomes, removed, added = [], [], []
    changed = 0
    for d in days:
        base = set(d['lists']['direction'])
        picks = set(d['lists'][arm])
        changed += base != picks
        for codes, target in ((picks, outcomes), (base - picks, removed), (picks - base, added)):
            target.extend(d['rows'][c]['actual'] for c in sorted(codes))
    return {'net': fmean(outcomes), 'losses': sum(x <= LOSS_THRESHOLD for x in outcomes),
            'severe': sum(x <= SEVERE for x in outcomes), 'positive': sum(x > 0 for x in outcomes),
            'changed': changed, 'wins': sum(g > 1e-12 for g in gaps), 'replaced': len(removed),
            'removedLoss': sum(x <= LOSS_THRESHOLD for x in removed), 'addedLoss': sum(x <= LOSS_THRESHOLD for x in added),
            'removedUp': sum(x > 0 for x in removed), 'addedUp': sum(x > 0 for x in added),
            'withoutBest': fmean(sorted(gaps)[:-1]) if len(gaps) > 1 else None,
            'withoutWorst': fmean(sorted(gaps)[1:]) if len(gaps) > 1 else None}


def comparison(windows):
    eligible = [w for w in windows if 'lists' in w]
    days = [paired_day(w) for w in eligible if not w['missing']]
    result = {'windows': len(eligible), 'paired': len(days), 'daily': days}
    if days:
        result['arms'] = {arm: summary_arm(days, arm) for arm in loss_guard.METHODS}
    return result


def summarize(db, daily, through):
    groups = defaultdict(list)
    for entry in daily:
        if 'lossReview' in entry:
            groups[entry['cutoff'], entry['distributionReview']['costBps']].append(entry['lossReview'])
    result, books = [], []
    for (cutoff, cost), windows in groups.items():
        holding = cutoff == '15:00'
        group = {'cutoff': cutoff, 'costBps': cost, 'start': windows[0]['day'], 'end': windows[-1]['day'],
                 'windows': len(windows), **classification(windows), 'buckets': buckets(windows, holding)}
        if holding:
            group['latest'] = windows[-1]['records']
        else:
            group['comparison'] = comparison(windows)
            group['sourcePairs'] = paired_sources(windows)
            # Missing outcomes never cancel an order. Execution alone determines fills.
            plans = {w['day']: w['lists'] for w in windows if 'lists' in w}
            data = accounts(db, plans, cutoff, cost, through, loss_guard.METHODS)
            books.extend(data)
            group['accounts'] = [{k: v for k, v in b.items() if k not in ('events', 'flags', 'curve')} for b in data]
        result.append(group)
    return {'version': loss_guard.VERSION, 'target': loss_guard.TARGET, 'groups': result}, books
