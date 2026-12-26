"""Freeze a separate direction study after the 09:35 quote list has closed."""
from collections import defaultdict
from datetime import datetime, timedelta
from math import isfinite

from finscope_market_data.overnight import opening_activity, opening_activity_shift, opening_ceiling
from finscope_market_data.overnight import opening_direction, opening_liquidity, opening_location, opening_supported
from finscope_market_data.overnight import opening_update
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'opening-location-forward-v1'


def key(day):
    return f'opening-location|{day}'


def bounds(day):
    start = datetime.fromisoformat(f'{day}T{opening_update.DEADLINE}')
    return start, start + timedelta(minutes=5)


def _dates(day):
    return list(reversed(opening_activity.previous_dates(day, opening_location.LOOKBACK)))


def history(db, day, codes):
    """Capture only earlier sessions, keeping missing exits and empty exchange dates in place."""
    dates = _dates(day)
    records = {d: {} for d in dates}
    for code in sorted(codes):
        first = {}
        for d, at, bar in opening_update.bars(db, code, dates[0] if dates else day, day):
            if d not in records:
                continue
            if at == opening_update.START:
                first[d] = bar
                records[d][code] = list(opening_location.observation(d, bar, None))
            elif d in first:
                records[d][code] = list(opening_location.observation(d, first[d], bar))
    return [[d, records[d]] for d in dates]


def _valid(prior, day, codes):
    if [d for d, _ in prior] != _dates(day):
        return False
    for _, items in prior:
        if not items.keys() <= codes:
            return False
        for point, floor, result in items.values():
            if (type(point) not in (int, float) or not isfinite(point) or abs(point) > 1.000001
                    or type(floor) is not bool or (floor and abs(point + 1) > 1.e-6)
                    or (result is not None and (type(result) is not int or result not in (-1, 0, 1)))):
                return False
    return True


def reserve(plan, quotes, prior):
    """Use only verified first quotes. Pool the two cutoffs within each fee before any settlement."""
    day = plan['day']
    orders = opening_liquidity.pooled(plan['groups'], quotes)
    if not orders or {c for group in orders.values() for c in group} != quotes.keys():
        return None
    limits = (plan['activityModel'].get('ceiling') or {}).get('references', {})
    first = {code: MinuteBar.model_validate(q['bar']) for code, q in quotes.items()}
    groups = []
    for cost, order in sorted(orders.items()):
        rows = []
        for c in sorted(order):
            q = quotes[c]
            rows.append(dict(code=c, primary=q['probability'], probability=q[opening_direction.BASE],
                             activityShift=q[opening_activity_shift.FIELD], liquidityScore=q[opening_liquidity.SCORE],
                             ceiling=opening_ceiling.at_ceiling(limits.get(c), first[c]),
                             rotationSelected=order[c][opening_liquidity.ROTATED]))
        opening_supported.choose(rows)
        fit = opening_location.choose(day, rows, first, prior)
        groups.append(dict(costBps=cost, location=fit, rows=rows))
    return dict(version=VERSION, day=day, origin='FORWARD', planId=plan['fingerprint'],
                quoteIds={c: quotes[c]['fingerprint'] for c in sorted(quotes)}, history=prior, groups=groups)


def verified(record, plan, quotes, through):
    """Reproduce the decisions from the sealed training history, never from a later minute archive."""
    try:
        day = plan['day']
        start, end = bounds(day)
        frozen = datetime.fromisoformat(record['frozenAt'])
        prior = record['history']
        if not start <= frozen < min(end, through) or not _valid(prior, day, quotes.keys()):
            return False
        value = reserve(plan, quotes, prior)
        if not value:
            return False
        value['frozenAt'] = frozen.isoformat()
        return (record == {**value, 'fingerprint': digest(value)}
                and record['fingerprint'] == digest({k: v for k, v in record.items() if k != 'fingerprint'}))
    except (ValueError, TypeError, OverflowError, AttributeError, KeyError):
        return False


def by_stock(records, ranked):
    """Match each sealed list with the existing conflict-aware, same-fee first settlements."""
    outcomes = {(g['costBps'], d['day']): {r['code']: r for r in d['rows']} for g in ranked for d in g['days']}
    results = defaultdict(list)
    for record in sorted(records, key=lambda item: item['day']):
        day = record['day']
        for group in record['groups']:
            cost = group['costBps']
            actual = outcomes.get((cost, day), {})
            if {r['code'] for r in group['rows']} != actual.keys():
                continue
            rows = []
            for forecast in group['rows']:
                item = actual[forecast['code']]
                move = item['actualMove'] if item['status'] == 'SETTLED' else None
                rows.append({**forecast, 'status': item['status'], 'verified': item.get('verified', False),
                             'actualMove': move, 'cutoffs': item['cutoffs'], 'name': item.get('name')})
            results[cost].append(dict(day=day, frozenAt=record['frozenAt'], location=group['location'],
                                     studyId=record['fingerprint'], rows=rows))
    groups = []
    for cost, days in sorted(results.items()):
        checked = [{**d, 'rows': [{**r, 'actualMove': r['actualMove'] if r['verified'] else None}
                                  for r in d['rows']]} for d in days]
        verified_only = opening_location.compare(checked, 'actualMove', include_primary=True)
        groups.append(dict(version=VERSION, costBps=cost, days=list(reversed(days)),
                           comparison=opening_location.compare(days, 'actualMove', include_primary=True),
                           verified=verified_only if verified_only['samples'] else None))
    return groups
