"""Re-fit the original half-hour forecast at different offsets on the same tail scans."""
from statistics import fmean, median

import numpy as np

from finscope_market_data.overnight import morning_leaders, morning_move, morning_pool
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS

VERSION = 'overnight-morning-scan-v1'
WARMUP, REFRESH, LOOKBACK = 160, 20, 240
TARGETS = ('trade', 'price')


def _marks(panel, cut, begin, stop, fit):
    raw = panel.training(cut, max(0, fit - LOOKBACK), fit)
    date = panel.dates[fit].item()
    model = morning_move.fit(raw, date)
    if model is None:
        raise ValueError(f'Insufficient training data for {date} {cut}')
    audit = model['audit']
    if not audit['trainingThrough'] < audit['calibrationStart'] <= audit['calibrationThrough'] < date:
        raise ValueError('Overlapping training, calibration and forecast periods')
    keys = set()
    for i in range(begin, stop):
        for scans in panel.lists.values():
            for row in scans[i][cut]:
                code = row['code']
                if np.isfinite(panel.x[cut][i, panel.index[code], 0]):
                    keys.add((i, code))
    ordered = sorted(keys)
    marks = {}
    if ordered:
        features = np.asarray([panel.x[cut][i, panel.index[c]] for i, c in ordered])
        probabilities = morning_move.forecast(model, features)[0].tolist()
        marks = dict(zip(ordered, probabilities, strict=True))
    record = dict(asOf=date, cutoff=cut, first=panel.dates[begin].item(),
                  last=panel.dates[stop - 1].item(), audit=audit)
    return marks, record


def issue(scans, marks, index):
    """Shrink on all issued names at each cutoff. Never substitute an earlier, easier-to-score exit."""
    issued = []
    for cut in CUTOFFS:
        codes = [r['code'] for r in scans[cut] if (index, r['code']) in marks[cut]]
        if not codes:
            continue
        before = [marks[cut][index, code] for code in codes]
        after = morning_pool.probabilities(before)
        for code, p, q in zip(codes, before, after, strict=True):
            issued.append(dict(code=code, cutoff=cut, base=p, trial=q))
    return issued


def _match(panel, index, issued):
    result = []
    latest = {r['code']: r for r in issued}
    for code, row in sorted(latest.items()):
        j = panel.index[code]
        trade = panel.moves[row['cutoff']][index, j]
        price = panel.prices[index, j]
        result.append({**row, 'trade': bool(trade > 0) if np.isfinite(trade) else None,
                       'price': bool(price > 0) if np.isfinite(price) else None})
    return result


def _score(days, target):
    selected = {}
    for day in days:
        for row in day['latest']:
            status = 'PAIRED' if row[target] is not None else 'MISSING'
            selected[day['day'], row['code']] = {**row, 'status': status, 'up': row[target]}
    result = morning_pool.comparison(selected)
    for day in result['history']:
        day.pop('changes')
    return result


def _schedule(panel, offset):
    last = len(panel.dates) - 1
    start = WARMUP - (REFRESH - offset) % REFRESH
    forecasts = {mode: [] for mode in panel.lists}
    fits = []
    for fit in range(start, last, REFRESH):
        begin, stop = max(fit, WARMUP), min(fit + REFRESH, last)
        marks = {}
        for cut in CUTOFFS:
            marks[cut], record = _marks(panel, cut, begin, stop, fit)
            fits.append(record)
        for i in range(begin, stop):
            for mode, scans in panel.lists.items():
                issued = issue(scans[i], marks, i)
                forecasts[mode].append(dict(day=panel.dates[i].item(), targetDay=panel.dates[i + 1].item(),
                                            issued=issued, latest=_match(panel, i, issued)))
    groups = {mode: dict(days=days, **{target: _score(days, target) for target in TARGETS})
              for mode, days in forecasts.items()}
    return dict(offset=offset, fits=fits, groups=groups)


def summarize(results):
    """Average changes across schedules. The number of independent dates does not increase."""
    first = results[0]
    days = first['history']
    expected = [(d['day'], d['forecasts'], d['samples'], d['up']) for d in days]
    for r in results[1:]:
        if [(d['day'], d['forecasts'], d['samples'], d['up']) for d in r['history']] != expected:
            raise ValueError('Inconsistent coverage across morning model schedules')
    if not first['samples']:
        return None
    # selection_effect sums contributions by day before resampling. Its interval is a
    # rate, so the number of offsets cancels from the numerator and denominator.
    effect = morning_pool.daily_effect(d for r in results for d in r['history'])
    gains = [r['trial']['correct'] - r['base']['correct'] for r in results]

    def mean_change(key):
        return fmean(r['trial'][key] - r['base'][key] for r in results)

    worst = [g - r['unscoredChanges'] for g, r in zip(gains, results, strict=True)]
    quota = {key: fmean(r['fixedQuota'][key] for r in results)
             for key in ('days', 'tied', 'replaced', 'confirmedGain', 'minGain', 'maxGain')}
    return dict(samples=first['samples'], forecasts=first['forecasts'], days=first['days'],
                allUp=first['up'], allNonUp=first['samples'] - first['up'], schedules=len(results),
                better=sum(g > 0 for g in gains), tied=sum(g == 0 for g in gains), gains=gains,
                meanBase=fmean(r['base']['correct'] for r in results),
                meanTrial=fmean(r['trial']['correct'] for r in results),
                meanGain=fmean(gains), medianGain=median(gains), minGain=min(gains), maxGain=max(gains),
                meanHitGain=mean_change('hits'), meanFalseCallGain=mean_change('falseCalls'),
                meanWorstGain=fmean(worst), betterWorst=sum(g > 0 for g in worst),
                meanBrierChange=mean_change('brier'),
                meanStockEffect=effect['stockEffect'] / len(results),
                meanCallCountEffect=effect['callCountEffect'] / len(results), meanFixedQuota=quota,
                stockBlockInterval95=effect.get('stockBlockInterval95'),
                gainBlockInterval95=effect.get('gainBlockInterval95'))


def compare(panel, *, all_offsets=False):
    if len(panel.dates) <= WARMUP + 1:
        raise ValueError('Insufficient morning scan dates after warm-up')
    schedules = [_schedule(panel, offset) for offset in range(REFRESH if all_offsets else 1)]
    summary = {}
    for mode in panel.lists:
        selected = [s['groups'][mode] for s in schedules]
        identities = [digest([[(d['day'], r['cutoff'], r['code']) for r in d['issued']] for d in g['days']])
                      for g in selected]
        if len(set(identities)) != 1:
            raise ValueError('Different issued names across morning model schedules')
        summary[mode] = {}
        for target in TARGETS:
            result = summarize([g[target] for g in selected])
            if result:
                result['leaders'] = morning_leaders.compare([g['days'] for g in selected], target)
            summary[mode][target] = result
    return dict(version=VERSION, trial=morning_pool.VERSION, origin='REPLAY', eligible=False, prospective=False,
                warmup=WARMUP, refresh=REFRESH, lookback=LOOKBACK,
                lists=panel.lists, schedules=schedules, summary=summary)
