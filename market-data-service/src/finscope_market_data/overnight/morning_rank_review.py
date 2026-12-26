"""Evaluate only actually sealed, two-window morning rank comparisons on identical quotes."""
from collections import defaultdict

from finscope_market_data.overnight import morning_pool, morning_rank_forward
from finscope_market_data.overnight.opening_transfer_metrics import block_intervals
from finscope_market_data.overnight.tail_selection import CUTOFFS

TARGETS = ('trade', 'price', 'verifiedPrice')
ARMS = ('base', 'pooled', 'ranked')


def matched(day, entries, cost, prices, issued):
    """Use the same latest issue, calibrated parent and independently frozen prices for both comparisons."""
    selected = {}
    for cut in CUTOFFS:
        entry = entries[cut]
        window = entry['selectionReview']
        parent = entry['study']['morningPool']
        if window['morningId'] != parent['morningId'] or window['costBps'] != cost:
            raise ValueError('Wrong morning rank settlement cohort')
        probabilities = {(r['code'], r['reportId']): r['probability'] for r in parent['rows']}
        selected.update(morning_pool.records(entry, probabilities))
    records = []
    for row in issued:
        code, cutoff = row['code'], row['cutoff']
        original = selected[day, code]
        if not original or original['cutoff'] != cutoff or original['trial'] != row['trial']:
            raise ValueError('Unverified morning rank quote')
        mark = prices.get((day, code, cutoff), {})
        price = mark.get('up') if mark.get('status') == 'PRICED' else None
        if price is not None and (mark['base'] != original['base'] or mark['trial'] != row['trial']):
            raise ValueError('Morning rank price belongs to another quote')
        if price is not None and type(price) is not bool:
            raise ValueError('Invalid morning price direction')
        records.append(dict(code=code, cutoff=cutoff, base=original['base'], pooled=row['trial'],
                            trade=original.get('up'), price=price,
                            verifiedPrice=price if mark.get('verified') is True else None))
    return records


def _labels(day, entries, cost, prices):
    studies = {cut: entries[cut]['study'] for cut in CUTOFFS}
    value = studies[CUTOFFS[-1]]['morningRank']
    issued = morning_rank_forward.verified(value, day, studies, cost)
    records = matched(day, entries, cost, prices, issued)
    for row in records:
        row.update(base=row['base'] > .5, pooled=row['pooled'] > .5, ranked=row['code'] in value['selected'])
    return records


def _counts(rows, target):
    known = [r for r in rows if r[target] is not None]
    result = dict(samples=len(known), up=sum(r[target] for r in known))
    for arm in ARMS:
        result[arm] = dict(correct=sum(r[arm] == r[target] for r in known),
                           hits=sum(r[arm] and r[target] for r in known),
                           errors=sum(r[arm] and not r[target] for r in known))
    uncertain = [r for r in rows if r[target] is None and r['pooled'] != r['ranked']]
    result['removedMissing'] = sum(r['pooled'] for r in uncertain)
    result['addedMissing'] = sum(r['ranked'] for r in uncertain)
    return result


def _summary(history, target):
    items = [d[target] for d in history]
    result = {key: sum(item[key] for item in items) for key in ('samples', 'up', 'removedMissing', 'addedMissing')}
    for arm in ARMS:
        result[arm] = {key: sum(item[arm][key] for item in items) for key in ('correct', 'hits', 'errors')}
    hits = result['ranked']['hits'] - result['pooled']['hits']
    result.update(hitLower=hits - result['removedMissing'], hitUpper=hits + result['addedMissing'])
    settled = [d for d in items if d['samples']]
    gain = [d['ranked']['correct'] - d['pooled']['correct'] for d in settled]
    result.update(days=len(settled), **block_intervals([d['samples'] for d in settled], gain=gain))
    return result


def review(entries, pool):
    cost = pool['costBps']
    batches, duplicate = defaultdict(dict), set()
    for entry in entries:
        if (entry['cutoff'] in CUTOFFS and entry['study'].get('origin') == 'FORWARD'
                and entry['study'].get('costBps') == cost):
            batch = batches[entry['day']]
            if entry['cutoff'] in batch:
                duplicate.add(entry['day'])
            batch[entry['cutoff']] = entry
    prices = {(r['day'], r['code'], r['cutoff']): r for r in (pool.get('priceCheck') or {}).get('rows', [])}
    history = []
    invalid = 0
    for day, batch in sorted(batches.items()):
        late = batch.get(CUTOFFS[-1], {}).get('study', {})
        if 'morningRank' not in late:
            invalid += int(bool(late.get('morningRankError')))
            continue
        if day in duplicate:
            invalid += 1
            continue
        try:
            records = _labels(day, batch, cost, prices)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            invalid += 1
            continue
        value = late['morningRank']
        model = value['release']['model']
        changes = [row for row in records if row['pooled'] != row['ranked']]
        item = dict(day=day, sealedAt=value['sealedAt'], status=value['status'], modelId=value['release']['fingerprint'],
                    trainedThrough=model['through'], trainingDays=model['days'], forecasts=len(records),
                    slots=len(value['selected']), changes=changes)
        for target in TARGETS:
            item[target] = _counts(records, target)
        history.append(item)
    if not history and not invalid:
        return None
    return dict(version=morning_rank_forward.VERSION, eligible=False, invalid=invalid, history=history,
                forecasts=sum(d['forecasts'] for d in history), slots=sum(d['slots'] for d in history),
                replaced=sum(len(d['changes']) // 2 for d in history),
                summary={target: _summary(history, target) for target in TARGETS})
