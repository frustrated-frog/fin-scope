from copy import deepcopy
from datetime import date
import json

import pytest

from finscope_market_data.overnight import morning_market_replay as replay, morning_market_shift as shift
from finscope_market_data.overnight import morning_scan_panel as dataset, opening_scan
from finscope_market_data.overnight.tail_selection import CUTOFFS
from test_overnight_morning_market_shift import issued
from test_overnight_morning_scan import CODES, DATES, cli, market
from test_overnight_opening_scan import bar


def test_same_candidates_and_independent_scan_times_before_nomination():
    dates = DATES[:9]
    original = market(dates)
    control = dataset.collect(original, dates, CODES)
    panel = dataset.collect(original, dates, CODES, include_turnover=True)
    assert panel.lists == control.lists
    assert len(panel.lists['price'][6]['14:30']) < len(CODES)
    assert panel.price_turnover[0] == dict.fromkeys(CUTOFFS)
    assert panel.price_turnover[6] == {'14:30': 40 * 5_000_000, '14:45': 44 * 5_000_000}
    # The fixture shares one tape across all 20 stocks.
    original[6][1][CODES[0]]['14:25'] = bar(dates[6], '14:25', 10, 8_000_000)
    later = dataset.collect(original, dates, CODES, include_turnover=True)
    assert later.price_turnover[6] == {'14:30': 40 * 5_000_000, '14:45': 44 * 5_000_000 + 3_000_000}


def test_turnover_uses_the_scanners_accepted_codes_before_candidate_selection():
    dates = DATES[:3]
    codes = CODES + ['688001.SH']
    sessions = [(d, {c: {t: bar(d, t, 10., amount=(j + 1) * 1_000_000) for t in opening_scan.SESSION}
                     for j, c in enumerate(codes)}) for d in dates]
    panel = dataset.collect(sessions, dates, codes, include_turnover=True)
    assert panel.price_turnover[1]['14:30'] == 40 * 10_500_000
    assert panel.price_turnover[1]['14:45'] == 44 * 10_500_000


def test_activities_are_aligned_by_slot_and_only_prior_daily_packages_are_opened(tmp_path, monkeypatch):
    panel = dataset.Panel(DATES[:9], CODES)
    panel.price_turnover = [{'14:30': 1 + i, '14:45': 9 - i} for i in range(8)]
    panel.price_turnover[1]['14:30'] = None
    loaded = []

    def previous(root, stamp):
        loaded.append(stamp)
        return .25, 'previous'

    monkeypatch.setattr(replay, '_previous', previous)
    contexts = replay.contexts(panel, 6, tmp_path)
    assert loaded == DATES[5:7]
    assert contexts[DATES[6]]['activity'] == {'14:30': None, '14:45': 0.}
    assert contexts[DATES[7]]['activity'] == {'14:30': 1., '14:45': 0.}
    assert contexts[DATES[7]]['previous'] == DATES[6]
    with pytest.raises(ValueError, match='Incomplete'):
        replay.contexts(panel, 4, tmp_path)


def test_missing_package_is_a_gap_and_wrong_calendar_dates_cannot_be_read(tmp_path, monkeypatch):
    assert replay._previous(tmp_path, DATES[5]) == (None, None)
    (tmp_path / (DATES[5].replace('-', '') + '.zip')).write_bytes(b'dated-package')

    def parse(raw, day):
        assert day == date.fromisoformat(DATES[5])
        assert raw == b'dated-package'
        return []

    monkeypatch.setattr(replay.TdxDailyPackageService, 'parse_research_session', parse)
    ratio, package_id = replay._previous(tmp_path, DATES[5])
    assert ratio is None and len(package_id) == 64


def schedule(offset, rows):
    days = []
    for i in range(5, 9):
        latest = [{**r, 'price': i % 2 == 0, 'trade': None} for r in rows]
        days.append(dict(day=DATES[i], targetDay=DATES[i + 1], issued=rows, latest=latest))
    return dict(offset=offset, groups={mode: dict(days=days) for mode in ('price', 'volume')})


def test_cumulative_guard_resets_per_mode_and_schedule_and_cannot_consume_results(tmp_path, monkeypatch):
    panel = dataset.Panel(DATES[:10], CODES)
    panel.price_turnover = [dict.fromkeys(CUTOFFS, i + 1) for i in range(9)]
    calls = issued([.47] * 9 + [.53] * 9)
    for row in calls:
        row['trial'] = row['base']
    other = [{**row, 'base': .5, 'trial': .5} for row in calls]
    parent = dict(warmup=5, schedules=[schedule(0, calls), schedule(1, other)])
    original = deepcopy(parent)
    monkeypatch.setattr(replay, '_previous', lambda *args: (1., 'previous'))
    result = replay.compare(panel, parent, tmp_path)
    assert parent == original
    assert result['price'] == result['volume']
    assert [r['differences'] for r in result['price']['days']] == [[9, 0], [18, 0], [18, 0], [18, 0]]
    assert result['price']['days'][-1]['statuses'] == ['COUNT_LIMIT', 'APPLIED']
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert '因判涨数量限制保留原值 2 日' in ''.join(cli.market_lines(result['price'], 'price'))
    assert not result['eligible'] and not result['prospective']
    for day in parent['schedules'][0]['groups']['price']['days']:
        for row in day['latest']:
            row['price'] = not row['price']
    for day in parent['schedules'][1]['groups']['price']['days']:
        for row in day['latest']:
            row['price'] = not row['price']
    changed = replay.compare(panel, parent, tmp_path)
    assert changed['price']['days'] == result['price']['days']


def test_short_scan_has_no_usable_activity_and_must_not_backfill():
    before = shift.turnover([dict(instrumentCode=c, amount=1.) for c in CODES])
    history = [before] * shift.HISTORY
    assert shift.activity(history, shift.turnover([])) is None
    assert opening_scan.HistoricalScan(False).scan_with_observations(DATES[1], {})[1] == {
        '14:30': [], '14:45': []}
