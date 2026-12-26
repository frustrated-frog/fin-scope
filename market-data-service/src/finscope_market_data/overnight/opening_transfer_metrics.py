"""Paired diagnostics. Collapse all disjoint lists on a trading day before resampling."""
from collections import defaultdict
from statistics import fmean

import numpy as np

from finscope_market_data.overnight import opening_activity_shift, opening_flat, opening_marks, opening_quota, opening_shape
from finscope_market_data.overnight import opening_liquidity, opening_supported


def selection_effect(pairs):
    """Split a change in correct calls into changes in call counts and stock choice.

    Each pair is one session of one independently fitted list. With k calls among n
    stocks and u rises, assigning the same k calls uniformly gives k*u/n expected
    hits. Each extra hit also prevents one false alarm at fixed k.
    """
    daily = defaultdict(lambda: [0, 0, 0, 0.])
    for day, base, trial in pairs:
        n, up = base['samples'], base['up']
        if n <= 0 or (n, up) != (trial['samples'], trial['up']):
            raise ValueError('Expected paired daily scores')
        more_calls = trial['hits'] + trial['falseAlarms'] - base['hits'] - base['falseAlarms']
        row = daily[day]
        row[0] += n
        row[1] += base['correct']
        row[2] += trial['correct']
        row[3] += more_calls * (2 * up - n) / n
    if not daily:
        return None
    counts, base, trial, volume = np.asarray([daily[d] for d in sorted(daily)]).T
    gain = trial - base
    selection = gain - volume
    result = {'days': len(daily), 'samples': int(sum(counts)), 'base': int(sum(base)), 'trial': int(sum(trial)),
              'gain': int(sum(gain)), 'callCountEffect': float(sum(volume)), 'stockEffect': float(sum(selection))}
    result.update(block_intervals(counts, gain=gain, stock=selection))
    return result


def block_intervals(counts, *, resamples=5000, **changes):
    """Sample five consecutive dates on a circle after combining all lists from each date."""
    n = len(counts)
    if n < 20:
        return {}
    starts = np.random.default_rng(2026).integers(n, size=(resamples, (n + 4) // 5))
    draws = ((starts[:, :, None] + np.arange(5)) % n).reshape(len(starts), -1)[:, :n]
    sizes = np.asarray(counts)[draws].sum(axis=1)
    result = {}
    for name, delta in changes.items():
        rates = np.asarray(delta)[draws].sum(axis=1) / sizes
        result[name + 'BlockInterval95'] = np.quantile(rates, [.025, .975]).tolist()
    return result


def monthly_selection(groups, *, base='probability', trial='resolution'):
    """Use the original exit definition and compare only forecasts on identical observations."""
    months = defaultdict(list)
    for group in groups:
        for period in group['periods']:
            for day in period['days']:
                rows = [{'up': r['move'] > 0, 'base': r[base], 'trial': r[trial]}
                        for r in day['rows'] if r['move'] is not None]
                if rows:
                    scores = opening_marks.direction_scores(rows, ('base', 'trial'))
                    months[day['day'][:7]].append((day['day'], scores['base'], scores['trial']))
    return ({month: selection_effect(months[month]) for month in sorted(months)},
            selection_effect(pair for batch in months.values() for pair in batch))


def difference(delta, counts):
    total = sum(delta)
    result = {'gain': total, 'gainWithoutBest': total - max(delta) if len(delta) > 1 else None,
              'wins': sum(v > 0 for v in delta), 'losses': sum(v < 0 for v in delta)}
    if len(delta) >= 2:
        # Whole-session paired bootstrap, including sessions with zero change.
        draws = np.random.default_rng(2026).integers(len(delta), size=(5000, len(delta)))
        gains = np.asarray(delta)[draws].sum(axis=1)
        sizes = np.asarray(counts)[draws].sum(axis=1)
        result['rateInterval95'] = np.quantile(gains / sizes, [.025, .975]).tolist()
    return result


def _directions(batches, target):
    daily = defaultdict(list)
    same_count = 0
    for day, rows in batches:
        scored = [r for r in rows if r[target] is not None]
        if scored:
            daily[day].extend(scored)
            same_count += opening_flat.same_count_correct(
                (r['code'], r['blend'], r['bounded'], r[target] > 0) for r in scored)
    all_rows = [r for rows in daily.values() for r in rows]
    result = {'days': len(daily), 'samples': len(all_rows), 'sameCountCorrect': same_count}
    if not all_rows:
        return result
    counts = [len(rows) for rows in daily.values()]
    correct = {'allUp': [sum(r[target] > 0 for r in rows) for rows in daily.values()]}
    correct['allNonUp'] = [n - k for n, k in zip(counts, correct['allUp'])]
    fields = ['probability', 'blend', 'bounded']
    if 'resolution' in all_rows[0]:
        fields.append('resolution')
        result['calibrationMissing'] = sum(r.get('calibrationMissing', False) for r in all_rows)
        result['resolutionSameCount'] = sum(opening_flat.same_count_correct(
            (r['code'], r['probability'], r['resolution'], r[target] > 0) for r in rows if r[target] is not None)
            for _, rows in batches)
    if 'flatHistory' in all_rows[0]:
        fields.append('flatHistory')
        result['flatHistoryFallbacks'] = sum(r['flatHistoryFallback'] for r in all_rows)
        result['flatHistorySameCount'] = sum(opening_flat.same_count_correct(
            (r['code'], r['resolution'], r['flatHistory'], r[target] > 0) for r in rows if r[target] is not None)
            for _, rows in batches)
    if 'activityShift' in all_rows[0]:
        fields.append('activityShift')
        result['activityShiftChanges'] = opening_activity_shift.changes(all_rows, 'flatHistory', 'activityShift', target)
    for field in fields:
        correct[field] = [sum((r[field] > .5) == (r[target] > 0) for r in rows) for rows in daily.values()]
        result[field] = {
            'correct': sum(correct[field]), 'hits': sum(r[field] > .5 and r[target] > 0 for r in all_rows),
            'falseAlarms': sum(r[field] > .5 and r[target] <= 0 for r in all_rows),
            'dailyBrier': fmean(fmean((r[field] - (r[target] > 0)) ** 2 for r in rows) for rows in daily.values())}
    result['allUp'] = sum(correct['allUp'])
    result['allNonUp'] = sum(correct['allNonUp'])
    result['atCeiling'] = sum(r['ceiling'] for r in all_rows)
    result['aboveCeiling'] = sum(r['ceiling'] and r[target] > 0 for r in all_rows)
    for candidate in fields[2:]:
        result[candidate + 'Vs'] = {key: difference([a - b for a, b in zip(correct[candidate], seq)], counts)
                                    for key, seq in correct.items() if key != candidate}
    return result


def _ranks(batches, target):
    daily = defaultdict(list)
    for day, rows in batches:
        if any('shapeRank' in r for r in rows):
            daily[day].extend(rows)
    if not daily:
        return None
    result = {'days': len(daily)}
    counts, up = [], {}
    for _, key in opening_shape.RANKS:
        picks = [[r for r in rows if key in r] for rows in daily.values()]
        sizes = [len(chosen) for chosen in picks]
        if counts and counts != sizes:
            raise ValueError('Ranked lists have different quotas')
        counts = sizes
        priced = [[r for r in chosen if r[target] is not None] for chosen in picks]
        up[key] = [sum(r[target] > 0 for r in chosen) for chosen in priced]
        result[key] = {'selected': sum(counts), 'settled': sum(map(len, priced)), 'up': sum(up[key])}
    # Difference in confirmed rises per reserved slot, not conditional on settlement.
    result['shapeVs'] = {key: difference([a - b for a, b in zip(up['shapeRank'], seq)], counts)
                         for key, seq in up.items() if key != 'shapeRank'}
    return result


def _orders(batches, target, summary):
    if any(opening_liquidity.SCORE in row for _, rows in batches for row in rows):
        summary['liquidityOrder'] = opening_liquidity.compare(batches, target=target)
    if any(opening_liquidity.ROTATED in row for _, rows in batches for row in rows):
        summary['activityQuota'] = opening_liquidity.compare_activity(batches, target=target)
    if any(opening_supported.SELECTED in row for _, rows in batches for row in rows):
        summary['supportedDirection'] = opening_supported.compare(batches, target=target)


def combined(groups):
    """Aggregate scored sessions without merging the quotas of independently fitted lists."""
    batches = [(day['day'], day['rows']) for g in groups for p in g['periods'] for day in p['days']]
    return combined_batches(batches)


def combined_batches(batches):
    """Use the same endpoints and controls on fixed and changing lists."""
    batches = list(batches)
    result = {target: _directions(batches, target) for target in ('move', 'priceMove')}
    if any('flatHistory' in row for _, rows in batches for row in rows):
        for target, summary in result.items():
            summary['flatHistoryQuota'] = opening_quota.compare(
                batches, base='resolution', trial='flatHistory', target=target)
    if any('activityShift' in row for _, rows in batches for row in rows):
        for target, summary in result.items():
            summary['activityShiftQuota'] = opening_quota.compare(
                batches, base='flatHistory', trial='activityShift', target=target)
    for target, summary in result.items():
        _orders(batches, target, summary)
    return result


def summarize(groups):
    """Compare added observations without re-ranking on post-session coverage."""
    periods = defaultdict(list)
    used, ranges = set(), None
    for group in groups:
        codes = set(group['codes'])
        if used & codes:
            raise ValueError('Overlapping fixed lists')
        used.update(codes)
        dates = [(p['first'], p['last']) for p in group['periods']]
        if ranges is not None and dates != ranges:
            raise ValueError('Mismatched evaluation periods')
        ranges = dates
        for period in group['periods']:
            periods[period['first'], period['last']].extend(period['days'])
    results = []
    for index, ((first, last), days) in enumerate(periods.items()):
        batches = [(d['day'], d['rows']) for d in days]
        result = {'first': first, 'last': last, 'quotes': sum(d['quotes'] for d in days),
                  'forecasts': sum(len(rows) for _, rows in batches)}
        for target in ('move', 'priceMove'):
            scores = _directions(batches, target)
            scores['ranks'] = _ranks(batches, target)
            _orders(batches, target, scores)
            if index == 1 and any('known' in r for _, rows in batches for r in rows):
                if any('known' not in r for _, rows in batches for r in rows):
                    raise ValueError('Incomplete coverage comparison')
                for name, known in (('existing', True), ('additional', False)):
                    subset = [(day, [r for r in rows if r['known'] == known]) for day, rows in batches]
                    scores[name] = _directions(subset, target)
            result[target] = scores
        results.append(result)
    return results
