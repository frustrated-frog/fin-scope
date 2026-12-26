"""Apply the fixed pairwise research rule to the *same* historical scan and retraining schedule."""
from collections import Counter
from statistics import fmean

from finscope_market_data.overnight import morning_pairwise as ranker
from finscope_market_data.overnight.morning_scan_replay import TARGETS
from finscope_market_data.overnight.opening_transfer_metrics import block_intervals
from finscope_market_data.overnight.tail_selection import CUTOFFS


def _measure(rows, before, after, target):
    up = {r['code'] for r in rows if r[target] is True}
    unknown = {r['code'] for r in rows if r[target] is None}
    non_up = len(rows) - len(up) - len(unknown)
    hits = len(up & after) - len(up & before)
    base_missing, trial_missing = len(unknown & before), len(unknown & after)
    errors = base_missing - trial_missing - hits
    correct = non_up + 2 * len(up & before) - len(before) + base_missing
    removed = len((before - after) & unknown)
    added = len((after - before) & unknown)
    return dict(samples=len(rows) - len(unknown), baseCorrect=correct, gain=hits - errors,
                baseHits=len(up & before), hitGain=hits, falseCallGain=errors,
                baseMissing=base_missing, trialMissing=trial_missing,
                lower=hits - removed, upper=hits + added, worst=hits - errors - removed - added)


def _schedule(panel, mode, schedule, inputs, blocks, lookback):
    fits = {}
    for record in schedule['fits']:
        if record['cutoff'] == CUTOFFS[0]:
            fits[record['first']] = record['asOf']
    dates = {str(day): i for i, day in enumerate(panel.dates)}
    days, models = [], []
    model = None
    for entry in schedule['groups'][mode]['days']:
        day = entry['day']
        if day in fits:
            fit = dates[fits[day]]
            if fit > dates[day]:
                raise ValueError('Future pairwise training date')
            model = ranker.fit(panel.dates, blocks, max(0, fit - lookback), fit)
            models.append(model)
        if not model:
            raise ValueError('Missing pairwise training window')
        # Send only the already issued names and probabilities to the ranker, never the labels.
        latest = {r['code']: r for r in entry['issued']}
        issued = [latest[c] for c in sorted(latest)]
        after, status, scores = ranker.choose(issued, inputs[dates[day]], model)
        before = {r['code'] for r in issued if r['trial'] > .5}
        rows = entry['latest']
        paired = [(r['code'], r['cutoff'], r['trial']) for r in rows]
        if len(before) != len(after) or paired != [(r['code'], r['cutoff'], r['trial']) for r in issued]:
            raise ValueError('Inconsistent morning pairwise quota or labels')
        record = dict(day=day, asOf=model['asOf'], status=status, slots=len(before), scores=scores,
                      added=sorted(after - before), removed=sorted(before - after))
        for target in TARGETS:
            record[target] = _measure(rows, before, after, target)
        days.append(record)
    return dict(offset=schedule['offset'], fits=models, days=days)


def _summary(schedules, target):
    totals = []
    daily = {}
    for run in schedules:
        counts = Counter()
        for d in run['days']:
            scores = d[target]
            counts.update(scores)
            counts.update(slots=d['slots'], replaced=len(d['added']))
            delta = daily.setdefault(d['day'], Counter())
            delta.update(samples=scores['samples'], gain=scores['gain'], slots=d['slots'], hits=scores['hitGain'])
        totals.append(counts)
    keys = ('baseCorrect', 'gain', 'baseHits', 'hitGain', 'falseCallGain', 'baseMissing', 'trialMissing',
            'lower', 'upper', 'worst', 'slots', 'replaced')
    means = {key: fmean(t[key] for t in totals) for key in keys}
    result = dict(samples=totals[0]['samples'], offsets=len(totals), mean=means,
                  moreHits=sum(t['hitGain'] > 0 for t in totals), fewerHits=sum(t['hitGain'] < 0 for t in totals))
    # Aggregate all offsets of a date before sampling. Every missing call still consumes one slot.
    for denominator, key in [('samples', 'gain'), ('slots', 'hits')]:
        chosen = [daily[d] for d in sorted(daily) if daily[d][denominator]]
        result.update(block_intervals([r[denominator] for r in chosen], **{key: [r[key] for r in chosen]}))
    return result


def compare(panel, report):
    """An optional replay. Keep the original schedules, forecasts and summary untouched."""
    result = dict(version=ranker.VERSION, reference=report['trial'], origin='REPLAY', prospective=False, eligible=False)
    for mode in panel.lists:
        inputs = [ranker.ranked_inputs(panel, mode, i) for i in range(len(panel.dates) - 1)]
        # Entries after the final possible training cutoff can never be training observations.
        blocks = [ranker.differences(panel, i, *inputs[i]) for i in range(len(panel.dates) - 3)]
        runs = [_schedule(panel, mode, s, inputs, blocks, report['lookback']) for s in report['schedules']]
        summary = {target: _summary(runs, target) for target in TARGETS}
        result[mode] = dict(schedules=runs, summary=summary)
    return result
