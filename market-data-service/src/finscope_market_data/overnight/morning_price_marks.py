"""Observe both half-hour price endpoints in one original, post-maturity market response."""
from collections import defaultdict
from datetime import date, datetime
import json

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import opening_marks
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import TARGET
from finscope_market_data.overnight.v2_evidence import exit_action

VERSION = 'overnight-morning-prices-v1'
PENDING = ('NOT_DUE', 'COLLECTING')


def key(day, code):
    return f'morning-price|{day}|{code}'


def snapshot(code, parents, first, last, source, requested, frozen):
    value = {'version': VERSION, 'code': code, 'parents': parents, 'source': source,
             'requestedAt': requested.isoformat(), 'frozenAt': frozen.isoformat(),
             'first': first.model_dump(mode='json'), 'last': last.model_dump(mode='json')}
    return {**value, 'fingerprint': digest(value)}


def capture(store, clock, requested, fresh, cohorts, *, price_key=key):
    """Reuse the settlement response without issuing requests or relying on a 09:35 forecast."""
    day = str(requested.date())
    start, end = opening_marks.bounds(day)
    if not start <= requested < end:
        return
    parents = defaultdict(dict)
    for cut, pool in cohorts.items():
        for row in pool['rows']:
            parents[row['code']][cut] = pool['fingerprint']
    for code in sorted(parents.keys() & fresh.keys()):
        batch = fresh[code]
        last = opening_marks.target(batch, day)
        if not last:
            continue
        first = [bar for bar in batch if bar.ended_at == datetime.fromisoformat(f'{day}T09:35')]
        if len(first) != 1 or first[0].amount <= 0:
            continue
        store.freeze_window(price_key(day, code), clock, requested, end,
                            lambda at: snapshot(code, parents[code], first[0], last, batch.source, requested, at))


def read_mark(db, day, code, cut, parent, through, has_actions, *, price_key=key):
    raw = db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (price_key(day, code),)).fetchone()
    if not raw:
        return {'status': 'NO_MARK'}
    try:
        mark = json.loads(raw[0])
        requested, frozen = (datetime.fromisoformat(mark[k]) for k in ('requestedAt', 'frozenAt'))
        start, end = opening_marks.bounds(day)
        if frozen >= through:
            return {'status': 'NO_MARK'}
        first, last = (MinuteBar.model_validate(mark[k]) for k in ('first', 'last'))
        if (not start <= requested <= frozen < end or mark['parents'][cut] != parent
                or mark['source'] not in opening_marks.SOURCES or min(first.amount, last.amount) <= 0
                or first.ended_at != datetime.fromisoformat(f'{day}T09:35')
                or last.ended_at != datetime.fromisoformat(f'{day}T{TARGET}')
                or mark != snapshot(code, mark['parents'], first, last, mark['source'], requested, frozen)):
            return {'status': 'INVALID_MARK'}
    except (KeyError, ValueError, TypeError, OverflowError):
        return {'status': 'INVALID_MARK'}
    action = exit_action(db, code, day, through)[0] if has_actions else 'UNKNOWN'
    if action == 'EX_DATE':
        return {'status': 'EX_DATE'}
    return {'status': 'PRICED', 'open': first.open, 'end': last.close, 'up': last.close > first.open,
            'source': mark['source'], 'frozenAt': mark['frozenAt'], 'verified': action == 'VERIFIED',
            'onePrice': first.high == first.low or last.high == last.low}


def price_index(pool):
    """The two tail windows have already been merged. Never let a later duplicate override an outcome."""
    prices, duplicates = {}, set()
    for mark in (pool.get('priceCheck') or {}).get('rows', []):
        key = mark['day'], mark['code']
        if key in prices:
            duplicates.add(mark['day'])
        prices[key] = mark
    return prices, duplicates


def _check_observation(mark, start, end, through):
    if through is not None or 'frozenAt' in mark:
        frozen = datetime.fromisoformat(mark['frozenAt'])
        if not start <= frozen < end or (through is not None and frozen >= through):
            raise ValueError('Morning price outside the review window')
    if type(mark['up']) is not bool:
        raise ValueError('Invalid morning price direction')
    if through is not None or 'open' in mark or 'end' in mark:
        first, last = number(mark['open']), number(mark['end'])
        if first is None or last is None or min(first, last) <= 0 or (last > first) != mark['up']:
            raise ValueError('Inconsistent morning price direction')


def comparison_status(signal, through, tracked, mark, original):
    """Explain unsettled changes at the review cutoff without reading a subsequent snapshot."""
    target = next_session(date.fromisoformat(signal))
    if not target:
        if mark:
            raise ValueError('Morning price has no verified target session')
        return 'UNKNOWN_SESSION'
    start, end = opening_marks.bounds(str(target))
    if through is not None and through <= start:
        if mark:
            raise ValueError('Morning price precedes its collection window')
        return 'NOT_DUE' if tracked else 'NOT_TRACKED'
    if not mark:
        if not tracked:
            return 'NOT_TRACKED'
        return 'COLLECTING' if through is not None and through < end else 'NO_MARK'
    if ((through is not None and not tracked) or mark['cutoff'] != original['cutoff']
            or mark.get('targetDay', str(target)) != str(target)
            or mark['base'] != original['base'] or mark['trial'] != original['trial']):
        raise ValueError('Morning price belongs to another forecast')
    status = mark['status']
    if status == 'PRICED':
        _check_observation(mark, start, end, through)
    elif status not in ('NO_MARK', 'INVALID_MARK', 'EX_DATE') or mark.get('up') is not None:
        raise ValueError('Unexpected morning price evidence')
    if status == 'NO_MARK' and (mark.get('collecting') if through is None else through < end):
        return 'COLLECTING'
    return status


def review(db, through, selected, parents):
    """Choose the latest forecast before looking at the quotes. Do not infer an unobserved price."""
    if not any(parents.values()):
        return None
    has_actions = db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_action_verification'").fetchone()
    rows = []
    for (signal, code), parent in sorted(parents.items()):
        row = selected[signal, code]
        if not parent or not row:
            continue
        target = next_session(date.fromisoformat(signal))
        if not target:
            continue
        start, end = opening_marks.bounds(str(target))
        if through <= start:
            continue
        price = read_mark(db, str(target), code, row['cutoff'], parent, through, has_actions)
        mark = dict(day=signal, targetDay=str(target), code=code, cutoff=row['cutoff'], **price,
                    base=row['base'], trial=row['trial'], tradeLabel=row['status'] == 'PAIRED')
        if price['status'] == 'NO_MARK' and through < end:
            mark['collecting'] = True
        if mark['tradeLabel'] and 'up' in price:
            mark['directionChanged'] = price['up'] != row['up']
        rows.append(mark)
    if not rows:
        return None
    result = opening_marks.summarize(rows, ('base', 'trial'))
    result.update(version=VERSION, target=TARGET, forecasts=result.pop('quotes'),
                  collecting=sum(1 for r in rows if r.get('collecting')),
                  directionChanges=sum(r.get('directionChanged', False) for r in rows))
    return result
