"""Observe both half-hour price endpoints in one original, post-maturity market response."""
from collections import defaultdict
from datetime import date, datetime
import json

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import opening_marks
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import TARGET
from finscope_market_data.overnight.v2_evidence import exit_action

VERSION = 'overnight-morning-prices-v1'


def key(day, code):
    return f'morning-price|{day}|{code}'


def snapshot(code, parents, first, last, source, requested, frozen):
    value = {'version': VERSION, 'code': code, 'parents': parents, 'source': source,
             'requestedAt': requested.isoformat(), 'frozenAt': frozen.isoformat(),
             'first': first.model_dump(mode='json'), 'last': last.model_dump(mode='json')}
    return {**value, 'fingerprint': digest(value)}


def capture(store, clock, requested, fresh, cohorts):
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
        store.freeze_window(key(day, code), clock, requested, end,
                            lambda at: snapshot(code, parents[code], first[0], last, batch.source, requested, at))


def _read(db, day, code, cut, parent, through, has_actions):
    raw = db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (key(day, code),)).fetchone()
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
        if not target or through <= opening_marks.bounds(str(target))[0]:
            continue
        price = _read(db, str(target), code, row['cutoff'], parent, through, has_actions)
        mark = dict(day=signal, targetDay=str(target), code=code, cutoff=row['cutoff'], **price,
                    base=row['base'], trial=row['trial'], tradeLabel=row['status'] == 'PAIRED')
        if mark['tradeLabel'] and 'up' in price:
            mark['directionChanged'] = price['up'] != row['up']
        rows.append(mark)
    if not rows:
        return None
    result = opening_marks.summarize(rows, ('base', 'trial'))
    result.update(version=VERSION, target=TARGET, forecasts=result.pop('quotes'),
                  directionChanges=sum(r.get('directionChanged', False) for r in rows))
    return result
