import importlib.util
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import continuation, direction_dataset, morning_move, morning_pool
from finscope_market_data.overnight import morning_scan_panel as dataset, morning_scan_replay as replay
from finscope_market_data.overnight import opening_scan_replay
from finscope_market_data.overnight.tail_selection import CUTOFFS
from test_overnight_opening_scan import bar, tape


spec = importlib.util.spec_from_file_location(
    'morning_scan_cli', Path(__file__).parents[1] / 'scripts/evaluate_morning_scan.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
CODES = [f'600{i:03}.SH' for i in range(20)]
DATES = list(opening_scan_replay.sessions(date(2026, 1, 1), date(2026, 12, 20)))


def market(dates):
    return [(d, dict.fromkeys(CODES, tape(d))) for d in dates]


def test_decisions_end_at_cutoff_and_require_six_complete_previous_sessions():
    dates = DATES[:10]
    source = market(dates)
    code = CODES[0]
    grouped = {date.fromisoformat(day): rows[code] for day, rows in source}
    panel = dataset.collect(source, dates, CODES)
    assert np.isnan(panel.x['14:30'][:6]).all()
    for cut in CUTOFFS:
        vector = direction_dataset.direction_features(grouped, date.fromisoformat(dates[6]), cut, code)
        assert panel.x[cut][6, 0].tolist() == continuation.inputs(vector)
        assert panel.lists['price'][6][cut]
    # Neither the later scan nor the later entry can change the earlier decision.
    source[6][1][code] = dict(source[6][1][code])
    source[6][1][code].pop('14:40')
    source[7][1][code] = dict(source[7][1][code])
    source[7][1][code]['10:00'] = bar(dates[7], '10:00', 9.9)
    changed = dataset.collect(source, dates, CODES)
    assert changed.lists['price'][6]['14:30'] == panel.lists['price'][6]['14:30']
    np.testing.assert_array_equal(changed.x['14:30'][6], panel.x['14:30'][6])
    assert np.isnan(changed.x['14:45'][6, 0]).all()
    assert np.isnan(changed.moves['14:30'][6, 0])
    assert changed.prices[6, 0] == pytest.approx(-.01)
    assert np.isnan(changed.x['14:30'][7:, 0]).all()
    assert np.isfinite(changed.x['14:30'][7:, 1]).all()


@pytest.mark.parametrize('first,last', [(date(2021, 12, 24), date(2022, 1, 7)),
                                        (date(2022, 1, 21), date(2022, 2, 11)),
                                        (date(2024, 2, 1), date(2024, 2, 21)),
                                        (date(2025, 12, 24), date(2026, 1, 7))])
def test_verified_history_crosses_holidays_and_years_without_extending_the_live_calendar(first, last):
    dates = list(opening_scan_replay.sessions(first, last))
    assert len(dates) >= 8
    live = previous_session(date.fromisoformat(dates[6]))
    assert live is None
    older, current = market(dates), market(DATES[:len(dates)])
    for data in (older, current):
        for i, (session, rows) in enumerate(data):
            rows[CODES[0]] = {**rows[CODES[0]], '15:00': bar(session, '15:00', 10 + .02 * i)}
    panel = dataset.collect(older, dates, CODES)
    reference = dataset.collect(current, DATES[:len(dates)], CODES)
    for cut in CUTOFFS:
        assert np.isfinite(panel.x[cut][6]).all()
        np.testing.assert_array_equal(panel.x[cut], reference.x[cut])
        np.testing.assert_array_equal(panel.moves[cut], reference.moves[cut])
    assert previous_session(date.fromisoformat(dates[6])) == live
    grouped = {date.fromisoformat(d): m[CODES[0]] for d, m in older}
    assert direction_dataset.direction_features(grouped, date.fromisoformat(dates[6]), '14:30', CODES[0]) is None


@pytest.mark.parametrize('offset', [0, 1])
def test_direction_history_rejects_repeated_or_future_dates(offset):
    grouped = {date.fromisoformat(d): m[CODES[0]] for d, m in market(DATES[:9])}
    dates = sorted(grouped)
    prior = dict(zip(dates[1:], dates[:-1], strict=True))
    prior[dates[6]] = dates[6 + offset]
    assert direction_dataset.direction_features(
        grouped, dates[6], '14:30', CODES[0], prior_session=prior.get) is None


def test_missing_historical_exchange_day_is_not_a_holiday_or_a_shorter_feature_window():
    dates = list(opening_scan_replay.sessions(date(2024, 2, 1), date(2024, 2, 29)))
    assert dates[5:7] == ['2024-02-08', '2024-02-19']
    source = market(dates)
    del source[5][1][CODES[0]]
    panel = dataset.collect(source, dates, CODES)
    assert np.isnan(panel.x['14:30'][6:12, 0]).all()
    assert np.isfinite(panel.x['14:30'][12, 0]).all()
    assert np.isfinite(panel.x['14:30'][6:12, 1]).all()
    incomplete = dates[:5] + dates[6:]
    with pytest.raises(ValueError, match='consecutive'):
        dataset.collect(market(incomplete), incomplete, CODES)
    holiday = dates[:6] + ['2024-02-09'] + dates[6:]
    with pytest.raises(ValueError, match='consecutive'):
        dataset.collect(market(holiday), holiday, CODES)


def test_missing_single_price_and_zero_amount_bars_are_distinct():
    bars = tape(DATES[1])
    entry = bar(DATES[0], '14:40', 10)
    assert dataset.outcomes(entry, bars) == pytest.approx((.03, .03))
    for stamp in ('09:35', '10:00'):
        single = bars[stamp].model_copy(update={'open': 10, 'close': 10, 'high': 10, 'low': 10})
        trade, price = dataset.outcomes(entry, {**bars, stamp: single})
        assert trade is None and price == pytest.approx(.03 if stamp == '09:35' else 0.)
        assert dataset.outcomes(entry, {**bars, stamp: bar(DATES[1], stamp, 10, amount=0)}) == (None, None)
    assert dataset.outcomes(entry, {}) == (None, None)


def test_shrink_before_merging_and_do_not_backfill_a_missing_late_exit():
    panel = dataset.Panel(DATES[:2], CODES)
    codes = CODES[:6]
    scores = [.41, .62, .56, .59, .55, .63]
    scans = {'14:30': [{'code': c} for c in codes], '14:45': [{'code': codes[0]}]}
    marks = {'14:30': {(0, c): p for c, p in zip(codes, scores, strict=True)}, '14:45': {(0, codes[0]): .49}}
    panel.moves['14:30'][0] = .01
    panel.prices[0] = 0.
    issued = replay.issue(scans, marks, 0)
    assert [r['trial'] for r in issued] == [*morning_pool.probabilities(scores), .49]
    latest = replay._match(panel, 0, issued)
    assert len(latest) == 6
    assert latest[0]['cutoff'] == '14:45' and latest[0]['trade'] is None and latest[0]['price'] is False
    assert all(r['trade'] for r in latest[1:])


def test_unsettled_changes_do_not_count_as_errors_but_reduce_the_worst_case_gain():
    days = [dict(day=DATES[0], latest=[
        dict(code=CODES[0], base=.51, trial=.49, trade=None, price=True),
        dict(code=CODES[1], base=.51, trial=.49, trade=False, price=False),
    ])]
    trade = replay._score(days, 'trade')
    price = replay._score(days, 'price')
    assert trade['unscoredChanges'] == trade['fixed'] == 1 and trade['broken'] == 0
    assert price['unscoredChanges'] == 0 and price['fixed'] == price['broken'] == 1
    summary = replay.summarize([trade])
    assert summary['meanGain'] == 1 and summary['meanWorstGain'] == summary['betterWorst'] == 0


def synthetic(size):
    panel = dataset.Panel(DATES[:size], CODES)
    generator = np.random.default_rng(7)
    for cut in CUTOFFS:
        panel.x[cut][:] = generator.normal(size=panel.x[cut].shape)
        panel.moves[cut][:] = generator.normal(scale=.02, size=panel.moves[cut].shape)
    panel.prices[:] = panel.moves['14:45']
    panel.lists['price'] = [{cut: [dict(code=c) for c in CODES] for cut in CUTOFFS} for _ in range(size - 1)]
    panel.lists['volume'] = [{cut: [] for cut in CUTOFFS} for _ in range(size - 1)]
    return panel


def test_original_model_is_fit_before_the_test_date_and_future_data_cannot_change_issued_scores():
    panel = synthetic(166)
    result = replay.compare(panel)
    first = result['schedules'][0]
    assert len(first['fits']) == 2
    for fit in first['fits']:
        assert fit['audit']['calibrationThrough'] < fit['asOf'] == DATES[160]
    for cut in CUTOFFS:
        panel.moves[cut][159:] *= -1
        panel.x[cut][161:] += 100
    later = replay.compare(panel)['schedules'][0]
    assert later['fits'] == first['fits']
    assert later['groups']['price']['days'][0]['issued'] == first['groups']['price']['days'][0]['issued']
    assert not result['eligible'] and not result['prospective']
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_refits_are_staggered_but_scores_cover_the_same_dates_once(monkeypatch):
    panel = synthetic(183)

    def fit(data, before):
        dates, exits, _, _ = data
        assert max(exits) < before
        return {'audit': dict(trainingThrough=dates[-100], calibrationStart=dates[-60],
                              calibrationThrough=exits[-1])}

    monkeypatch.setattr(morning_move, 'fit', fit)
    monkeypatch.setattr(morning_move, 'forecast', lambda model, x: (np.where(x[:, 0] > 0, .51, .46),))
    result = replay.compare(panel, all_offsets=True)
    assert len(result['schedules']) == 20
    for s in result['schedules']:
        assert s['fits'][0]['asOf'] == DATES[160 if not s['offset'] else 140 + s['offset']]
        assert [d['day'] for d in s['groups']['price']['days']] == DATES[160:182]
    scores = result['schedules'][0]['groups']['price']['trade']
    summary = result['summary']['price']['trade']
    assert summary['samples'] == 22 * len(CODES)
    assert summary['days'] == 22 and summary['schedules'] == 20
    assert summary['gainBlockInterval95'] == pytest.approx(scores['selectionEffect']['gainBlockInterval95'])
    assert summary['meanGain'] == pytest.approx(summary['meanStockEffect'] + summary['meanCallCountEffect'])
    assert summary['meanFixedQuota']['confirmedGain'] == scores['fixedQuota']['confirmedGain']
    assert summary['meanFixedQuota']['replaced'] == scores['fixedQuota']['replaced']
    result['source'] = dict(counts=CODES, first=DATES[0], last=DATES[182])
    assert '固定原判涨名额' in cli.markdown(result)
    assert '固定前三名' in cli.markdown(result)
    assert summary['leaders']['shared']['slots'] == 22 * 3
    assert summary['leaders']['shared']['gain'] == 0
    assert result['summary']['volume']['trade'] is None
    with pytest.raises(ValueError, match='Inconsistent coverage'):
        replay.summarize([scores, {**scores, 'history': scores['history'][1:]}])


def test_rejects_invalid_universes_dates_and_overlapping_fits(monkeypatch):
    with pytest.raises(ValueError, match='duplicate'):
        dataset.collect([], DATES[:2], CODES + [CODES[0]])
    with pytest.raises(ValueError, match='Insufficient sessions'):
        dataset.collect([], DATES[:2], CODES[:-1])
    with pytest.raises(ValueError, match='session'):
        dataset.collect(market([DATES[0], DATES[2]]), [DATES[0], DATES[2]], CODES)
    with pytest.raises(ValueError, match='Unexpected'):
        dataset.collect(market(DATES[1:3]), DATES[:2], CODES)
    with pytest.raises(ValueError, match='warm-up'):
        replay.compare(synthetic(161))
    monkeypatch.setattr(morning_move, 'fit', lambda data, before: None)
    with pytest.raises(ValueError, match='Insufficient training'):
        replay.compare(synthetic(162))
    bad = dict(trainingThrough=DATES[120], calibrationStart=DATES[120], calibrationThrough=DATES[150])
    monkeypatch.setattr(morning_move, 'fit', lambda data, before: {'audit': bad})
    with pytest.raises(ValueError, match='Overlapping'):
        replay.compare(synthetic(162))


def test_historical_cli_counts_empty_codes_and_keeps_source_readonly(tmp_path, monkeypatch):
    path = tmp_path / 'source.db'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE overnight_historical_minute (code, ended_at, payload)')
        db.executemany('INSERT INTO overnight_historical_minute VALUES (?,?,?)', [
            (CODES[0], b.ended_at.isoformat(), b.model_dump_json()) for b in tape(DATES[0]).values()])
        db.commit()
    before = path.read_bytes()
    monkeypatch.setattr(replay, 'compare', lambda panel, **options: {
        'warmup': 160, 'refresh': 20, 'lookback': 240,
        'summary': {mode: dict.fromkeys(replay.TARGETS) for mode in panel.lists}})
    first, last = date.fromisoformat(DATES[0]), date.fromisoformat(DATES[161])
    result = cli.evaluate(path, CODES, first, last)
    assert result['source']['counts'] == {CODES[0]: 48, **dict.fromkeys(CODES[1:], 0)}
    assert '交易口径无有效样本' in cli.markdown(result)
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match='162'):
        cli.evaluate(path, CODES, first, first)
