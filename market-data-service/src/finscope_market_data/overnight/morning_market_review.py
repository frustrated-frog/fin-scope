"""Compare the frozen market signal with the exact same stocks, cutoffs and price labels."""
from collections import Counter, defaultdict
import sqlite3

from finscope_market_data.overnight import morning_intraday_review as metrics, morning_market_forward as forward
from finscope_market_data.overnight import morning_market_inputs as inputs, morning_price_marks
from finscope_market_data.overnight import morning_rank_forward, morning_rank_review
from finscope_market_data.overnight.tail_selection import CUTOFFS

COMPARISONS = {'price': ('price', 'base'), 'vsPool': ('price', 'pooled'),
               'verifiedPrice': ('verifiedPrice', 'base'), 'trade': ('trade', 'base')}


def _source_check(context):
    """Each slot compares its own five past observations. Cross-slot sources may legitimately differ."""
    sources, mixed = {}, []
    for cut in CUTOFFS:
        series = [row['source'] if row and row['median'] is not None else None
                  for row in context['scans'][cut]]
        sources[cut] = series[-1]
        if len(set(series) - {None}) > 1:
            mixed.append(cut)
    return dict(scanSources=sources, mixedCutoffs=mixed)


def _source_groups(history):
    """This diagnostic splits applied days only. The primary score still includes both fallbacks."""
    groups = {}
    for day in history:
        if day['status'] != 'APPLIED':
            continue
        key = 'mixed' if day['mixedCutoffs'] else 'consistent'
        counts = groups.setdefault(key, Counter())
        price = day['price']
        counts.update(days=1, pricedDays=int(price['samples'] > 0), forecasts=day['forecasts'],
                      changedDays=int(bool(day['changes'])), changedCalls=len(day['changes']),
                      unpricedChanges=price['missingAdded'] + price['missingRemoved'])
        counts.update({name: price[name] for name in ('samples', 'baseCorrect', 'trialCorrect',
                                                      'gain', 'hitGain', 'falseCallGain')})
        for row in day['changes']:
            if row.get('priceStatus') in morning_price_marks.PENDING:
                counts['pendingChanges'] += 1
    return {key: dict(totals) for key, totals in groups.items()}


def _day(db, signal, entries, cost, prices, through):
    studies = {cut: entries[cut]['study'] for cut in CUTOFFS}
    value = forward.verified(db, signal, studies, cost)
    issued = morning_rank_forward.cohort(signal, studies, cost)
    records = morning_rank_review.matched(signal, entries, cost, prices, issued, through)
    for row in records:
        row['market'] = value['probabilities'][row['code']]
    scores = {key: metrics.daily(records, target, before, 'market')
              for key, (target, before) in COMPARISONS.items()}
    breadth, activity = inputs.values(value['context'], signal)
    return dict(day=signal, sealedAt=value['sealedAt'], status=value['status'], difference=value['difference'],
                breadth=breadth, activity=activity, gaps=value['context']['gaps'], forecasts=len(records),
                **_source_check(value['context']),
                changes=[r for r in records if (r['base'] > .5) != (r['market'] > .5)], **scores)


def _summary(history, name):
    totals = metrics.summarize([[d[name]] for d in history])
    if not totals:
        return None
    return dict(days=totals['days'], **totals['primary'])


def review(db, entries, pool, *, through=None):
    cost = pool['costBps']
    prices, duplicates = morning_price_marks.price_index(pool)
    groups = defaultdict(dict)
    for entry in entries:
        cut, study, signal = entry['cutoff'], entry['study'], entry['day']
        if cut not in CUTOFFS or study.get('origin') != 'FORWARD' or study.get('costBps') != cost:
            continue
        if cut in groups[signal]:
            duplicates.add(signal)
        groups[signal][cut] = entry
    history, invalid = [], 0
    for signal, batch in sorted(groups.items()):
        current = batch.get(CUTOFFS[-1], {}).get('study', {})
        if 'morningMarket' not in current:
            invalid += int(bool(current.get('morningMarketError')))
            continue
        if signal in duplicates:
            invalid += 1
            continue
        try:
            history.append(_day(db, signal, batch, cost, prices, through))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, sqlite3.Error):
            invalid += 1
    if not history and not invalid:
        return None
    counts = Counter(d['status'] for d in history)
    summary = {name: _summary(history, name) for name in COMPARISONS}
    for day in history:
        for name in COMPARISONS:
            if not day[name]['samples']:
                day[name].update(baseBrier=None, trialBrier=None)
    return dict(version=forward.VERSION, eligible=False, invalid=invalid, history=history,
                sourceGroups=_source_groups(history),
                forecasts=sum(d['forecasts'] for d in history), applied=counts['APPLIED'],
                missingContext=counts['MISSING_CONTEXT'], limited=counts['COUNT_LIMIT'], summary=summary)
