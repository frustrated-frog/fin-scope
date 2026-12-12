"""Group outcomes only after the three lists and report identities are fixed."""
from collections import defaultdict
from statistics import fmean

from finscope_market_data.overnight import environment


def buckets(groups, field):
    daily = defaultdict(list)
    for group in groups:
        labels = defaultdict(list)
        for r in group:
            labels[r[field] or 'UNKNOWN'].append(r)
        for name, rows in labels.items():
            daily[name].append(rows)
    result = []
    for name, days in sorted(daily.items()):
        info = {'name': name, 'count': sum(map(len, days)), 'windows': len(days)}
        for metric in ('actualUp', 'original', 'shadow', 'net', 'relativeNet'):
            eligible = [[r[metric] for r in day if r.get(metric) is not None] for day in days]
            available = [fmean(day) for day in eligible if day]
            info[metric] = fmean(available) if available else None
            info[metric + 'Days'] = len(available)
        result.append(info)
    return result


def outcomes(context, rows, errors):
    outcomes = {r['reportId']: r['labels'].get(environment.TARGET) for r in rows}
    observed = {r['code']: r for r in errors}
    nets = [label[1] for label in outcomes.values() if label]
    # Only use a full day's candidate pool for the within-day relative comparison.
    mean = fmean(nets) if nets and len(nets) == len(rows) else None
    records = []
    for item in context['rows']:
        label = outcomes.get(item['reportId'])
        records.append({**observed.get(item['code'], {}), 'code': item['code'],
                        'regime': context['market']['regime'], 'lane': item['lane'],
                        'tone': (item['industry'] or {}).get('tone'),
                        'net': label[1] if label else None,
                        'relativeNet': label[1] - mean if label and mean is not None else None})
    return records


def summary(windows):
    latest = windows[-1]['study']['environment']
    days = [w['environmentOutcomes'] for w in windows]
    rows = [r for day in days for r in day]
    return {'start': windows[0]['day'], 'end': windows[-1]['day'], 'windows': len(windows),
            'count': len(rows), 'covered': sum(bool(r['tone']) for r in rows),
            'regimes': buckets(days, 'regime'), 'industries': buckets(days, 'tone'),
            'lanes': buckets(days, 'lane') if windows[-1]['cutoff'] != '15:00' else [],
            'directionFit': latest['directionFit'], 'rankFit': latest['rankFit'], 'latest': latest['market']}
