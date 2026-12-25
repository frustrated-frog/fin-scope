"""Consistent inputs for chronological fixed-list opening diagnostics."""
from datetime import date
from itertools import chain
from math import isfinite

from finscope_market_data.overnight import opening_flat, opening_update as model
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.tail_selection import MIN_PEERS

WARMUP = 'FIRST_BAR_WARMUP'


def _date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('Expected ISO calendar date')
    return parsed


def check_archive(data, codes, previous, *, warmup=False):
    control = data['origin'] == 'FIRST_BAR_GAP_CONTROL' and data['version'] == opening_flat.VERSION
    training = warmup and previous is None and data['origin'] == WARMUP and data['version'] == model.VERSION
    if (not (control or training)
            or len(codes) < MIN_PEERS or len(set(codes)) != len(codes) or sorted(data['codes']) != codes):
        raise ValueError('Expected fixed-list archives of the same version and universe')
    first, last = _date(data['first']), _date(data['last'])
    days = [w['day'] for w in data['windows']]
    if (first > last or (previous and previous >= first) or days != sorted(set(days))
            or any(not first <= _date(d) <= last for d in days)):
        raise ValueError('Archives must be chronological and non-overlapping')
    return last


def quotes(window, universe):
    day = window['day']
    result = {}
    for row in window['rows']:
        code = row['code']
        bar = MinuteBar.model_validate(row['bar'])
        if code in result or code not in universe or not model.usable(bar, day, model.START):
            raise ValueError('Invalid or duplicate first bar')
        result[code] = bar
    return result


def settle(window, bars):
    batch = []
    for row in window['rows']:
        code, move = row['code'], row['move']
        if move is None:
            continue
        if type(move) not in (int, float) or not isfinite(move) or move <= -1:
            raise ValueError('Invalid raw return')
        batch.append((window['day'], code, model.features(bars[code]), move))
    return batch


def fit(history, day):
    if len(history) < model.CALIBRATION_DAYS:
        return None
    first = model.history_start(history[-model.CALIBRATION_DAYS][0])
    while history[0][0] < first:
        history.popleft()
    return model.fit(chain.from_iterable(batch for _, batch in history), day)
