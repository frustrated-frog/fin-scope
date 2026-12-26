"""Matched changes in next-morning direction. Keep missing prices and resampling on the original dates."""
from collections import Counter
from statistics import fmean

from finscope_market_data.overnight.morning_pool import measure
from finscope_market_data.overnight.opening_transfer_metrics import block_intervals

RESAMPLES = 10_000


def daily(rows, target, before, after):
    """Score after both lists are fixed. An unknown result affects only stocks whose call changed."""
    settled = [dict(row, up=row[target]) for row in rows if row[target] is not None]
    old, new = measure(settled, before), measure(settled, after)
    changes = [(row[before] > .5, row[after] > .5) for row in rows if row[target] is None]
    removed = sum(a and not b for a, b in changes)
    added = sum(b and not a for a, b in changes)
    gain = new['correct'] - old['correct']
    hits = new['hits'] - old['hits']
    errors = new['falseCalls'] - old['falseCalls']
    return dict(forecasts=len(rows), samples=len(settled), up=sum(r['up'] for r in settled),
                baseCorrect=old['correct'], trialCorrect=new['correct'], gain=gain,
                baseHits=old['hits'], trialHits=new['hits'], hitGain=hits,
                baseFalse=old['falseCalls'], trialFalse=new['falseCalls'], falseCallGain=errors,
                missingAdded=added, missingRemoved=removed, worst=gain - added - removed,
                minHitGain=hits - removed, maxHitGain=hits + added, maxFalseCallGain=errors + added,
                baseBrier=old['brier'] if settled else 0., trialBrier=new['brier'] if settled else 0.)


def summarize(batches):
    """Each batch contains all offsets of one signal date, ordered with the original fit first."""
    if not batches:
        return None
    offsets = len(batches[0])
    totals = [Counter() for _ in range(offsets)]
    counts, gains = [], []
    for batch in batches:
        if len(batch) != offsets or len({(s['forecasts'], s['samples'], s['up']) for s in batch}) != 1:
            raise ValueError('Expected matched coverage across morning training schedules')
        for total, scores in zip(totals, batch, strict=True):
            total.update(scores)
        if batch[0]['samples']:
            counts.append(batch[0]['samples'])
            gains.append([scores['gain'] for scores in batch])
    if not counts:
        return None
    for total in totals:
        for key in ('baseBrier', 'trialBrier'):
            total[key] /= len(counts)
        total['brierChange'] = total['trialBrier'] - total['baseBrier']
    primary = dict(totals[0])
    mean = {key: fmean(s[key] for s in totals) for key in primary}
    original, average = [g[0] for g in gains], [fmean(g) for g in gains]
    intervals = block_intervals(counts, resamples=RESAMPLES, original=original, average=average)
    for name, record, delta in (('original', primary, original), ('average', mean, average)):
        record['gainWithoutBest'] = record['gain'] - max(delta) if len(counts) > 1 else None
        record['gainBlockInterval95'] = intervals.get(name + 'BlockInterval95')
    return dict(days=len(counts), samples=sum(counts), offsets=offsets, primary=primary, mean=mean,
                gains=[r['gain'] for r in totals], better=sum(t['gain'] > 0 for t in totals),
                betterWorst=sum(t['worst'] > 0 for t in totals))
