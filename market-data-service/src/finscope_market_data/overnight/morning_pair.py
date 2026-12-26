"""Research-only update of the 14:45 half-hour direction using the same stock's 14:30 signal."""
from collections import defaultdict

from finscope_market_data.overnight import morning_level, morning_pool
from finscope_market_data.overnight.tail_selection import CUTOFFS

VERSION = 'overnight-morning-pair-v1'


def combine(single, earlier):
    """Pair only issued forecasts for this cost and day, before looking up any outcomes."""
    combined = {}
    for key, p in single.items():
        prior = earlier.get(key[0])
        combined[key] = (prior + p) / 2 if prior is not None else p
    return combined


def _compare(cost, entries, levels):
    latest, paired, late = {}, {}, {}
    early, early_level, adjusted = {}, {}, {}
    inputs = []
    for (day, cut), entry in sorted(entries.items()):
        morning = entry['study']['morningMove']
        if morning['fingerprint'] != entry['selectionReview']['morningId'] or morning['asOf'] != f'{day}T{cut}:00':
            raise ValueError('Unverified morning comparison')
        inputs.append({'day': day, 'cutoff': cut, 'morningId': morning['fingerprint']})
        earlier = early.get(day, {})
        # Reserve decisions before asking for either leg's first observed settlement.
        current = morning_pool.freeze(morning)
        single = {(r['code'], r['reportId']): r['probability'] for r in current['rows']}
        combined = combine(single, earlier)
        if cut == CUTOFFS[0]:
            early[day] = {code: p for (code, _), p in single.items()}
        if levels is not None:
            values, audit = levels[morning['fingerprint']]
            if values.keys() != single.keys():
                raise ValueError('Incomplete level comparison')
            inputs[-1]['level'] = audit
            selected = combine(values, early_level.get(day, {}))
            if cut == CUTOFFS[0]:
                early_level[day] = {code: p for (code, _), p in values.items()}
            for key, record in morning_pool.records(entry, selected):
                adjusted[key] = {**record, 'neutral': audit['slope'] == 0.}
        latest.update(morning_pool.records(entry, single))
        for key, record in morning_pool.records(entry, combined):
            paired[key] = {**record, 'bothIssued': key[1] in earlier}
            if cut == CUTOFFS[1]:
                late[key] = paired[key]
    incremental = {k: {**r, 'base': latest[k]['trial']} for k, r in paired.items()}
    result = {'costBps': cost, 'inputs': inputs, 'bothIssued': sum(r['bothIssued'] for r in paired.values()),
              'single': morning_pool.comparison(latest), 'paired': morning_pool.comparison(paired),
              'late': morning_pool.comparison(late), 'incremental': morning_pool.comparison(incremental)}
    if levels is not None:
        control = {k: {**r, 'base': paired[k]['trial']} for k, r in adjusted.items()}
        neutral = {k: r for k, r in adjusted.items() if r['neutral']}
        result['level'] = {'version': morning_level.VERSION, 'overall': morning_pool.comparison(adjusted),
                           'vsPaired': morning_pool.comparison(control), 'neutral': morning_pool.comparison(neutral)}
    return result


def replay(entries, *, levels=None):
    """Accept only reviewed parent forecasts. All trial arms are calculated retrospectively."""
    batches = defaultdict(dict)
    for entry in entries:
        window = entry['selectionReview']
        cost = window['costBps']
        key = entry['day'], entry['cutoff']
        if key[1] not in CUTOFFS or key in batches[cost]:
            raise ValueError('Unexpected or duplicate tail decision')
        batches[cost][key] = entry
    return {'version': VERSION, 'poolVersion': morning_pool.VERSION, 'eligible': False, 'prospective': False,
            'groups': [_compare(cost, group, levels) for cost, group in sorted(batches.items())]}
