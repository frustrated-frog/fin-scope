"""Research-only update of the 14:45 half-hour direction using the same stock's 14:30 signal."""
from collections import defaultdict

from finscope_market_data.overnight import morning_pool
from finscope_market_data.overnight.tail_selection import CUTOFFS

VERSION = 'overnight-morning-pair-v1'


def _issue(morning, earlier):
    current = morning_pool.freeze(morning)
    single, combined = {}, {}
    for row in current['rows']:
        key = row['code'], row['reportId']
        p = row['probability']
        single[key] = p
        prior = earlier.get(row['code'])
        combined[key] = (prior + p) / 2 if prior is not None else p
    return single, combined


def _compare(cost, entries):
    latest, paired, late = {}, {}, {}
    early = {}
    inputs = []
    for (day, cut), entry in sorted(entries.items()):
        morning = entry['study']['morningMove']
        if morning['fingerprint'] != entry['selectionReview']['morningId'] or morning['asOf'] != f'{day}T{cut}:00':
            raise ValueError('Unverified morning comparison')
        inputs.append({'day': day, 'cutoff': cut, 'morningId': morning['fingerprint']})
        earlier = early.get(day, {})
        # Reserve decisions before asking for either leg's first observed settlement.
        single, combined = _issue(morning, earlier)
        if cut == CUTOFFS[0]:
            early[day] = {code: p for (code, _), p in single.items()}
        latest.update(morning_pool.records(entry, single))
        for key, record in morning_pool.records(entry, combined):
            paired[key] = {**record, 'bothIssued': key[1] in earlier}
            if cut == CUTOFFS[1]:
                late[key] = paired[key]
    incremental = {k: {**r, 'base': latest[k]['trial']} for k, r in paired.items()}
    return {'costBps': cost, 'inputs': inputs, 'bothIssued': sum(r['bothIssued'] for r in paired.values()),
            'single': morning_pool.comparison(latest), 'paired': morning_pool.comparison(paired),
            'late': morning_pool.comparison(late), 'incremental': morning_pool.comparison(incremental)}


def replay(entries):
    """Accept only reviewed parent forecasts. The two trial arms are calculated retrospectively."""
    batches = defaultdict(dict)
    for entry in entries:
        window = entry['selectionReview']
        cost = window['costBps']
        key = entry['day'], entry['cutoff']
        if key[1] not in CUTOFFS or key in batches[cost]:
            raise ValueError('Unexpected or duplicate tail decision')
        batches[cost][key] = entry
    return {'version': VERSION, 'poolVersion': morning_pool.VERSION, 'eligible': False, 'prospective': False,
            'groups': [_compare(cost, group) for cost, group in sorted(batches.items())]}
