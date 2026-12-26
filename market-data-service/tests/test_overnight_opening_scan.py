import importlib.util
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_location as location, opening_scan as scan, opening_scan_replay as replay
from finscope_market_data.overnight.models import MinuteBar


spec = importlib.util.spec_from_file_location(
    'opening_scan_cli', Path(__file__).parents[1] / 'scripts/evaluate_opening_scan.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
CODES = [f'60000{n}.SH' for n in range(9)]


def bar(day, stamp, price, amount=5_000_000, volume=500_000):
    return MinuteBar(ended_at=f'{day}T{stamp}', open=10, high=10.4, low=9.9,
                     close=price, amount=amount, volume=volume)


def tape(day, *, active=True):
    return {stamp: bar(day, stamp, 10.3 if stamp != '15:00' else 10, amount=5_000_000 if active else 1000)
            for stamp in scan.SESSION}


def test_snapshots_use_only_finished_intervals_and_previous_close():
    before, day = '2026-07-01', '2026-07-02'
    code = CODES[0]

    def selected(bars):
        scanner = scan.HistoricalScan(False)
        assert not any(scanner.scan(before, {code: tape(before)}).values())
        return scanner.scan(day, {code: bars})

    full = tape(day)
    expected = selected(full)
    assert expected['14:30'][0]['lane'] == 'PRICE_STRENGTH'
    assert expected['14:45'] == expected['14:30']
    assert selected({s: b for s, b in full.items() if s <= '14:40'}) == expected
    del full['14:25']
    assert selected(full) == {'14:30': expected['14:30'], '14:45': []}
    del full['11:30']
    assert not any(selected(full).values())
    # A missing intervening close must never be substituted with an older one.
    scanner = scan.HistoricalScan(False)
    scanner.scan(before, {code: tape(before)})
    scanner.scan(day, {})
    assert not any(scanner.scan('2026-07-03', {code: tape('2026-07-03')}).values())


def test_volume_estimate_requires_five_complete_prior_sessions_and_no_later_bars():
    days = list(replay.sessions(date(2025, 6, 3), date(2025, 6, 13)))
    code = CODES[0]

    def picks(missing=False):
        scanner = scan.HistoricalScan(True)
        for index, day in enumerate(days[:5]):
            bars = tape(day)
            if missing and index == 1:
                del bars['13:05']
            assert not any(scanner.scan(day, {code: bars}).values())
        bars = {s: b for s, b in tape(days[5]).items() if s <= '14:20'}
        return scanner.scan(days[5], {code: bars})

    selected = picks()
    assert selected['14:30'][0]['lane'] == 'MOMENTUM'
    assert not selected['14:45']
    assert not any(picks(True).values())


def panel(count):
    dates = list(replay.sessions(date(2024, 1, 2), date(2024, 7, 1)))[:count]
    sessions = []
    for i, day in enumerate(dates):
        market = {}
        for j, code in enumerate(CODES):
            # Different candidates every day, but all names have training observations.
            bars = tape(day, active=j != i % len(CODES))
            bars['09:35'] = bar(day, '09:35', 10.01 + .01 * ((i + j) % 5), amount=1_000_000 + j * 100_000)
            bars['10:00'] = bar(day, '10:00', 10.12 if (i + j) % 2 else 10)
            market[code] = bars
        sessions.append((day, market))
    return sessions


def test_membership_and_rank_are_frozen_before_settlement_even_without_exits():
    sessions = panel(82)
    day, market = sessions[-1]
    original = replay.replay(sessions, CODES, location=True)
    assert [x['day'] for x in original['days']] == [d for d, _ in sessions[-2:]]
    previous, last = original['days']
    assert previous['through'] < previous['day'] == last['through'] < day
    assert last['trainingThrough'] < last['calibrationStart'] == sessions[-21][0]
    assert last['location']['training'] == 81
    assert last['location']['end'] == previous['day']
    first, second = [original['lists'][k]['cohorts'] for k in (-2, -1)]
    assert first != second
    expected = {p['code'] for p in second['14:30']}
    assert expected == {p['code'] for p in second['14:45']} == {p['code'] for p in last['rows']}
    missing, single, stale = sorted(expected)[:3]
    del market[missing]['10:00']
    for code, amount in [(single, 1000), (stale, 0)]:
        market[code]['10:00'] = MinuteBar(ended_at=day + 'T10:00', open=10, high=10, low=10, close=10, amount=amount)
    for code in expected.difference({missing, single, stale}):
        market[code]['10:00'] = bar(day, '10:00', 10.33)
    changed = replay.replay(sessions, list(reversed(CODES)), location=True)
    assert changed['lists'] == original['lists']
    assert changed['days'][0] == previous
    before, after = deepcopy(last), deepcopy(changed['days'][-1])
    for batch in (before, after):
        for row in batch['rows']:
            row.pop('move')
            row.pop('priceMove')
    assert before == after
    for field, lost in [('move', 3), ('priceMove', 2)]:
        check = changed['combined'][field]['supportedDirection']
        assert check['quotes'] == 16 and check['samples'] == 16 - lost
        assert check['trial']['calls'] == original['combined'][field]['supportedDirection']['trial']['calls']
        trial = changed['combined'][field]['openingLocation']
        assert trial['trainedDays'] == 2 and trial['samples'] == check['samples']
        assert trial['supported'] == check['trial']
        for key in ('location', 'position'):
            assert trial[key]['vsBase']['gain'] == trial[key]['correct'] - check['base']['correct']
            assert trial[key]['calls'] == original['combined'][field]['openingLocation'][key]['calls']
    del market[missing]['09:35']
    removed = replay.replay(sessions, CODES)['days'][-1]
    assert removed['noQuote'] == [missing]
    assert removed['trainId'] == last['trainId']


def test_research_calendar_includes_every_session_without_changing_live_dates():
    assert list(replay.sessions(date(2021, 9, 30), date(2021, 10, 8))) == ['2021-09-30', '2021-10-08']
    assert list(replay.sessions(date(2022, 1, 28), date(2022, 2, 7))) == ['2022-01-28', '2022-02-07']
    assert list(replay.sessions(date(2021, 9, 1), date(2021, 9, 1))) == ['2021-09-01']
    assert list(replay.sessions(date(2024, 9, 30), date(2024, 10, 8))) == ['2024-09-30', '2024-10-08']
    assert len(list(replay.sessions(date(2023, 7, 1), date(2024, 9, 30)))) == 305
    assert previous_session(date(2024, 10, 8)) is None
    with pytest.raises(ValueError, match='Unsupported'):
        list(replay.sessions(date(2021, 8, 31), date(2021, 9, 1)))
    bad = [('2026-07-01', {}), ('2026-07-03', {})]
    with pytest.raises(ValueError, match='consecutive'):
        replay.replay(bad, CODES)
    with pytest.raises(ValueError, match='universe'):
        replay.replay([], CODES + CODES)
    with pytest.raises(ValueError, match='timestamp'):
        replay.replay([('2026-07-01', {CODES[0]: {'09:35': bar('2026-06-30', '09:35', 10)}})], CODES)


def test_readonly_cli_keeps_empty_stocks_and_explicit_skips(tmp_path):
    days = panel(82)
    first, last = [date.fromisoformat(days[k][0]) for k in (0, -1)]
    days[-1] = (days[-1][0], {})
    path = tmp_path / 'study.db'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE overnight_historical_minute(code, ended_at, payload, PRIMARY KEY(code, ended_at))')
        db.executemany('INSERT INTO overnight_historical_minute VALUES (?, ?, ?)',
                       ((code, b.ended_at.isoformat(), b.model_dump_json()) for _, market in days
                        for code, bars in market.items() for b in bars.values()))
        db.commit()
    codes = CODES + ['000001.SZ']
    before = path.read_bytes()
    reports = cli.evaluate(path, codes, first, last)
    result = reports[False]
    assert result['source']['inputId'] == reports[True]['source']['inputId']
    assert result['source']['listsId'] != reports[True]['source']['listsId']
    assert reports[True] == cli.evaluate(path, codes, first, last, modes=(True,))[True]
    assert not result['eligible'] and not result['prospective']
    assert result['source']['counts']['000001.SZ'] == 0
    assert result['skipped'] == [dict(day=str(last), reason='NO_QUOTES', candidates=8)]
    assert len(result['days']) == 1
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert '量价名额重排' in cli.markdown(result)
    assert 'openingLocation' not in result['combined']['move']
    trial = cli.evaluate(path, codes, first, last, modes=(False,), location=True)[False]
    assert trial['source'] == result['source']
    assert trial['combined']['move']['supportedDirection'] == result['combined']['move']['supportedDirection']
    assert '双位置修正' in cli.markdown(trial)
    assert '单位置修正' in cli.markdown(trial)
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match='warm-up'):
        cli.evaluate(path, codes, first, first)
