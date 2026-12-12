"""Independent, chronological Top-3 research books. Never write to an investment ledger."""
from datetime import date, datetime, timedelta
import json

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.paper.engine import execute, money, new_book, INTERVAL


def bar_at(db, code, end):
    row = db.execute('SELECT payload FROM overnight_minute WHERE code=? AND ended_at=?',
                     (code, end.isoformat())).fetchone()
    return MinuteBar.model_validate_json(row[0]) if row else None


def attempt(db, book, code, side, end, budget):
    bar = bar_at(db, code, end)
    order = {'code': code, 'side': side, 'budget': budget, 'available': (end - INTERVAL).isoformat()}
    if bar is None or not bar.volume or bar.amount <= 0 or not bar.low - .005 <= bar.amount / bar.volume <= bar.high + .005:
        return {**order, 'action': '未成交', 'reason': '分钟行情缺失或量额无法核验'}
    return execute(book, order, bar, end)


def rights(db, code, day, through):
    for (raw,) in db.execute('''SELECT payload FROM overnight_action_verification
            WHERE code=? AND received_at>=? AND received_at<? ORDER BY received_at DESC''', (code, day, through.isoformat())):
        record = json.loads(raw)
        if record.get('status') == 'COVERED' and record['fromDate'] <= day <= record['throughDate']:
            return 'EX_DATE' if day in record['exDates'] else 'VERIFIED'
    return 'UNKNOWN'


def simulate(db, schedule, cutoff, capital, through):
    book = new_book(capital)
    marks, events, curve, flags = {}, [], [], []
    day = date.fromisoformat(min(schedule))
    last = min(next_session(date.fromisoformat(max(schedule))) or through.date(), through.date())
    has_actions = db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_action_verification'").fetchone()
    while day and day <= last and f'{day}T15:00' <= through.isoformat():
        stamp = str(day)
        exit_end = datetime.fromisoformat(stamp + 'T10:05')
        for code in list(book['positions']):
            status = rights(db, code, stamp, through) if has_actions else 'UNKNOWN'
            if status != 'VERIFIED':
                flags.append({'day': stamp, 'code': code, 'reason': status})
            events.append(attempt(db, book, code, 'SELL', exit_end, 0))
        entry_end = datetime.fromisoformat(f'{day}T{cutoff}') + timedelta(minutes=10)
        budget = book['cash'] / 3
        for code in schedule.get(stamp, []):
            if code in book['positions'] or len(book['positions']) >= 3:
                events.append({'code': code, 'side': 'BUY', 'action': '未成交', 'reason': '余仓占用',
                               'available': (entry_end - INTERVAL).isoformat()})
                continue
            event = attempt(db, book, code, 'BUY', entry_end, budget)
            events.append(event)
            if event['action'] == '成交':
                marks[code] = event['price']
        equity = book['cash']
        for code, position in book['positions'].items():
            close = bar_at(db, code, datetime.fromisoformat(stamp + 'T15:00'))
            if close:
                marks[code] = close.close
            else:
                flags.append({'day': stamp, 'code': code, 'reason': 'STALE_MARK'})
            equity += marks[code] * sum(q for _, q in position['lots'])
        curve.append({'day': stamp, 'cash': book['cash'], 'equity': money(equity), 'holdings': len(book['positions'])})
        day = next_session(day)
    if not curve:
        return None
    peak, drawdown = capital, 0.
    for point in curve:
        peak = max(peak, point['equity'])
        drawdown = min(drawdown, point['equity'] / peak - 1)
    return {'capital': capital, 'end': curve[-1]['day'], 'return': curve[-1]['equity'] / capital - 1,
            'drawdown': drawdown, 'fees': book['fees'], 'fills': book['fills'], 'unfilled': len(events) - book['fills'],
            'remaining': len(book['positions']), 'warnings': len(flags), 'events': events, 'curve': curve, 'flags': flags}
