"""Point-in-time intraday risk readings for the original scan and possible substitutes."""
from datetime import datetime, timedelta
from math import log
from statistics import median

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.pool_trial import passes_strength
from finscope_market_data.overnight.scan_path import MIN_OVERLAP
from finscope_market_data.overnight.staged_forecast import verified_market

LEAD = timedelta(minutes=3)
FLAGS = ('overheated', 'fade', 'stall')


def input_time(window):
    return datetime.fromisoformat(window['day'] + 'T' + window['cutoff']) - LEAD


def turnover(first, last):
    """Only compare increasing cumulative amounts from the same feed and trading day."""
    if (not first or first['day'] != last['day'] or first['source'] != last['source']
            or first['cutoff'] != '14:30' or last['cutoff'] != '14:45'
            or first['finishedAt'] > input_time(last).isoformat()):
        return {}
    moves = {}
    for code, row in last['rows'].items():
        old = first['rows'].get(code)
        if old and old['quoteAt'] < row['quoteAt'] and row['amount'] > old['amount']:
            moves[code] = (1 - old['amount'] / row['amount'],
                           (100 + row['changePct']) / (100 + old['changePct']) - 1)
    if len(moves) < MIN_OVERLAP:
        return {}
    center = median(share for share, _ in moves.values())
    if center <= 0:
        return {}
    return {code: (share / center, move) for code, (share, move) in moves.items()}


def reading(row, quote, flow):
    code = row['instrumentCode']
    growth = code.startswith(('300', '301'))
    change = row['changePct'] / 100
    heat = change / (.20 if growth else .10)
    ratio = number(row.get('volumeRatio'))
    if ratio is not None and ratio <= 0:
        ratio = None
    # Don't infer the high from a later close. Use only the high already known at the tape time.
    drawdown = number(quote.get('drawdown'))
    if drawdown is not None and -1 < drawdown <= 0 and quote['return'] > -1:
        high = max(1 + change, (1 + quote['return']) / (1 + drawdown))
        latest = change if row['quoteAt'] > quote['observedAt'] else quote['return']
        fade = 1 - (1 + latest) / high
    else:
        fade = None
    multiple, move = flow or (None, None)
    if flow:
        stall = multiple >= 1.5 and move <= .002
    elif ratio is not None:
        stall = ratio >= 2 and change <= .02
    else:
        stall = None
    return {'code': code, 'change': change, 'growth': growth, 'heat': heat,
            'amount': row['amount'], 'volumeRatio': ratio, 'multiple': multiple, 'move': move,
            'overheated': heat >= .8 - 1e-10, 'drawdown': fade,
            'fade': fade >= .02 - 1e-10 if fade is not None else None, 'stall': stall}


def features(r):
    """Fixed scales avoid fitting preprocessing on the evaluation period. Missingness is explicit."""
    return [r['heat'], int(r['growth']), log(r['amount'] / 1e9),
            int(r['overheated']), min(3., (r['drawdown'] or 0.) / .02),
            int(r['fade'] is None), int(bool(r['fade'])),
            min(3., (r['volumeRatio'] or 0.) / 2), int(r['volumeRatio'] is None),
            min(3., r['multiple'] or 0.), max(-3., min(3., (r['move'] or 0.) / .01)),
            int(r['move'] is None), int(bool(r['stall'])), int(r['stall'] is None)]


def inputs(db, windows, *, on_sample=None):
    available = db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_context_snapshot'").fetchone()
    first = {w['day']: w for w in windows if w['cutoff'] == '14:30'}
    result = {}
    for window in windows:
        day, slot = window['day'], window['cutoff']
        at = input_time(window).isoformat()
        if window['finishedAt'] > at:
            continue
        tape = verified_market(db, day, slot, at) if available else None
        quotes = tape[1] if tape else {}
        flows = turnover(first.get(day), window)
        rows = {}
        for code, row in sorted(window['rows'].items()):
            if row['selected'] or passes_strength(row, window['source']):
                rows[code] = reading(row, quotes.get(code, {}), flows.get(code))
        if on_sample is not None and tape:
            on_sample(window, rows, tape)
        result[day, slot] = {'asOf': at, 'rows': rows, 'marketAt': tape[0]['receivedAt'] if tape else None}
    return result
