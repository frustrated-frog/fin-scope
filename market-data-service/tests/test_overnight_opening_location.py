from datetime import date, timedelta

import pytest

from finscope_market_data.overnight import opening_location as location
from finscope_market_data.overnight.models import MinuteBar

DAY = '2026-11-30'


def first(day, price):
    return MinuteBar(ended_at=day + 'T09:35', open=price, low=9, high=11, close=10, amount=100)


def record(day, price, move):
    last = None
    if move is not None:
        last = MinuteBar(ended_at=day + 'T10:00', open=10, low=9, high=11, close=10 + move, amount=100)
    return location.observation(day, first(day, price), last)


def panel():
    rows = [dict(code=str(n), probability=.51, activityShift=.47, liquidityScore=.48, ceiling=n == 5)
            for n in range(7)]
    current = {r['code']: first(DAY, 11 if r['code'] == '6' else 10) for r in rows}
    history = []
    for i in range(60):
        day = str(date(2026, 7, 1) + timedelta(days=i))
        direction = 1 if i % 2 else -1
        # Six tradable exits, one flat. Only the missing seventh exit has a varying opening price.
        bars = {str(n): record(day, 10, move) for n, move in enumerate([1, 1, -1, -1, direction, 0])}
        bars['6'] = record(day, 10 + direction, None)
        bars['outside'] = record(day, 10 - direction, -direction)
        history.append((day, bars))
    return rows, current, history


def test_adjusts_for_an_opening_position_effect_even_with_missing_historical_exits():
    rows, current, history = panel()
    expected = location.choose(DAY, rows, current, history)
    assert expected['training'] == 60
    # Both standardized slopes contribute half the 0.1 deviation after the ridge penalty.
    assert expected['position'] == pytest.approx(.05)
    assert expected['floor'] == pytest.approx(.05)
    for r in rows:
        assert not r[location.CONTROL]
        assert r[location.SELECTED] == r[location.POSITION] == (not r['ceiling'])
        assert r['probability'] == .51
    current['6'] = first(DAY, 9)
    changed = location.choose(DAY, list(reversed(rows)), current, history)
    assert changed['position'] == pytest.approx(-.05)
    assert changed['floor'] == pytest.approx(-.05)
    assert not any(r[location.SELECTED] for r in rows)


def test_day_count_excludes_all_flat_or_thin_days_and_never_extends_the_window():
    rows, current, history = panel()
    day, bars = history[-1]
    bars['5'] = record(day, 10, None)
    assert location.choose(DAY, rows, current, history)['training'] == 59
    for code in current:
        bars[code] = record(day, 10, 0)
    fit = location.choose(DAY, rows, current, history)
    assert fit['training'] == 59 and fit['position'] == fit['floor'] == 0
    assert all(r[location.SELECTED] == r[location.CONTROL] for r in rows)
    for malformed in (history + [(DAY, bars)], history[::-1], history + history[-1:]):
        with pytest.raises(ValueError, match='window'):
            location.choose(DAY, rows, current, malformed)


def test_no_support_ties_and_incomplete_inputs():
    rows, current, _ = panel()
    for r in rows:
        r.update(probability=.5, activityShift=.5, liquidityScore=.99)
    location.choose(DAY, rows, current, [])
    assert not any(r[location.SELECTED] or r[location.POSITION] for r in rows)
    with pytest.raises(ValueError, match='quote set'):
        location.choose(DAY, rows + rows[:1], current, [])
    with pytest.raises(ValueError, match='first bar'):
        location.choose(DAY, rows, {**current, '0': first('2026-11-27', 10)}, [])
    rows[0]['ceiling'] = None
    with pytest.raises(ValueError, match='inputs'):
        location.choose(DAY, rows, current, [])
