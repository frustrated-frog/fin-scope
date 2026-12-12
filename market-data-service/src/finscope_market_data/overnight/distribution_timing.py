"""Compare same-day tail lists. Late bars are used only after all rankings have been fixed."""
from datetime import datetime
from math import isclose
from statistics import fmean

from finscope_market_data.overnight.v2_execution import bar_at

EARLY = '14:30'
LATE = '14:45'


def delayed_net(db, day, code, early, late, cost, through):
    # The 14:55 bar opens at 14:50, five minutes after the second decision.
    end = datetime.fromisoformat(day + 'T14:55')
    entry = early.get('proxyEntry')
    if end > through or not entry or entry <= 0 or early['actual'] is None:
        return {'status': 'UNSETTLED'}
    fee = cost / 10000
    exit_price = entry * (1 + early['actual'] + fee)
    if exit_price <= 0:
        return {'status': 'INVALID_EXIT'}
    try:
        bar = bar_at(db, code, end)
    except ValueError:
        bar = None
    valid = bar and bar.ended_at == end and bar.amount > 0 and bar.high > bar.low
    if late and late['actual'] is not None:
        # The minute store can be revised. The original settlement always has priority.
        price = late.get('proxyEntry')
        if not price or price <= 0 or not isclose(exit_price, price * (1 + late['actual'] + fee), abs_tol=1e-8):
            return {'status': 'INCONSISTENT_EXIT'}
        return {'status': 'FROZEN', 'entry': price, 'net': late['actual'],
                'revised': bool(valid and not isclose(bar.open, price, abs_tol=1e-8))}
    if not valid:
        return {'status': 'NO_BAR'}
    return {'status': 'BAR', 'entry': bar.open, 'net': exit_price / bar.open - 1 - fee}


def contrast(first, second, arms, delayed):
    if not first or not second:
        return None
    if 'metrics' not in first or 'metrics' not in second:
        return {}
    fixed = set().union(*first['lists'].values())
    complete = all('net' in delayed[c] for c in fixed)
    values = {}
    for arm in arms:
        codes = first['lists'][arm]
        values[arm] = {
            'early': first['metrics'][arm]['net'], 'late': second['metrics'][arm]['net'],
            'overlap': len(set(codes).intersection(second['lists'][arm])),
            'delayed': fmean(delayed[c]['net'] for c in codes) if complete else None,
            'fromBars': sum(delayed[c]['status'] == 'BAR' for c in codes),
            'revised': sum(delayed[c].get('revised', False) for c in codes),
        }
    return values


def aggregate(days, k, arms):
    eligible = [(day, row) for day, row in days if row is not None]
    paired = [(day, row) for day, row in eligible if row]
    split = [row for _, row in paired if row[arms[0]]['delayed'] is not None]
    result = {'k': k, 'windows': len(eligible), 'paired': len(paired), 'splitDays': len(split)}
    if not paired:
        return result
    result.update(start=paired[0][0], end=paired[-1][0])
    for arm in arms:
        changes = [r[arm]['late'] - r[arm]['early'] for _, r in paired]
        info = {name: fmean(r[arm][name] for _, r in paired) for name in ('early', 'late', 'overlap')}
        info.update(wins=sum(g > 1e-12 for g in changes),
                    withoutBest=fmean(sorted(changes)[:-1]) if len(changes) > 1 else None)
        if split:
            info['split'] = {name: fmean(r[arm][name] for r in split) for name in ('early', 'delayed', 'late')}
            info['split'].update({name: sum(r[arm][name] for r in split) for name in ('fromBars', 'revised')})
        result[arm] = info
    return result


def compare(db, series, through, arms, limits):
    output = []
    for (cutoff, cost, target), windows in series.items():
        if cutoff != EARLY:
            continue
        other = dict(series.get((LATE, cost, target), []))
        by_limit = {k: [] for k in limits}
        for day, first in windows:
            second = other.get(day)
            if not second:
                continue
            late = {r['code']: r for r in second['records']}
            delayed = {r['code']: delayed_net(db, day, r['code'], r, late.get(r['code']), cost, through)
                       for r in first['records']}
            second['delayedEarlyList'] = delayed
            for k in limits:
                values = contrast(first['pairs'][str(k)], second['pairs'][str(k)], arms, delayed)
                by_limit[k].append((day, values))
        if other:
            output.append({'target': target, 'costBps': cost,
                           'ranks': [aggregate(by_limit[k], k, arms) for k in limits]})
    return output
