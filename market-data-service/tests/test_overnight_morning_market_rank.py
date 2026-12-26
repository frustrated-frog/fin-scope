from copy import deepcopy
from datetime import date
import json
import sqlite3

import pytest

from finscope_market_data.overnight import morning_intraday_replay, morning_market_rank, morning_market_replay
from finscope_market_data.overnight import morning_scan_panel
from finscope_market_data.overnight.tail_selection import CUTOFFS
from test_overnight_morning_intraday_replay import example
from test_overnight_morning_scan import CODES, DATES, cli, synthetic


def replay(tmp_path, monkeypatch, breadth=.5):
    panel, row = example()
    panel.price_turnover = [dict.fromkeys(CUTOFFS, 1.) for _ in DATES[:162]]
    next_day = dict(day=DATES[161], targetDay=DATES[162], issued=[], latest=[])
    report = dict(warmup=160, lists=panel.lists, schedules=[])
    for offset in (0, 1):
        groups = {mode: dict(days=deepcopy([row, next_day])) for mode in panel.lists}
        report['schedules'].append(dict(offset=offset, groups=groups))
    monkeypatch.setattr(morning_market_replay, '_previous', lambda *args: (breadth, None))
    report['intradayRank'] = morning_intraday_replay.compare(panel, report)
    report['marketShift'] = morning_market_replay.compare(panel, report, tmp_path)
    return report


def test_preserves_shifted_quota_and_extremes_before_accessing_missing_prices(tmp_path, monkeypatch):
    report = replay(tmp_path, monkeypatch)
    original = deepcopy(report)
    trial = morning_market_rank.compare(report)
    assert report == original
    assert json.loads(json.dumps(trial, allow_nan=False)) == trial
    assert not trial['eligible'] and not trial['prospective']
    before = report['marketShift']['price']['days'][0]['probabilities'][0]
    ranked = trial['price']['days'][0]['probabilities'][0]
    assert sorted(ranked.values()) == sorted(before.values())
    assert sum(p > .5 for p in ranked.values()) == 8
    assert all(before[c] == ranked[c] for c in CODES[:3] + CODES[-3:] + [CODES[4]])
    assert before[CODES[5]] <= .5 < ranked[CODES[5]]
    summary = trial['price']['summary']
    assert summary['price']['vsMarket']['samples'] == 19
    assert summary['price']['vsMarket']['primary']['missingAdded'] == 1
    assert summary['trade']['marketRank'] is None
    assert '保持市场调整名额' in ''.join(cli.market_rank_lines(summary['price']))
    for schedule in report['schedules']:
        for row in schedule['groups']['price']['days'][0]['latest']:
            row.update(price=False, trade=True)
    changed = morning_market_rank.compare(report)
    assert changed['price']['days'] == trial['price']['days']
    assert changed['price']['summary'] != summary


def test_missing_market_keeps_intraday_control_and_its_original_count(tmp_path, monkeypatch):
    report = replay(tmp_path, monkeypatch, None)
    result = morning_market_rank.compare(report)
    for mode in report['lists']:
        assert report['marketShift'][mode]['days'][0]['statuses'] == ['MISSING_CONTEXT'] * 2
        assert result[mode]['days'][0]['probabilities'] == report['intradayRank'][mode]['days'][0]['probabilities']
        assert result[mode]['summary']['price']['vsRank']['gains'] == [0, 0]


@pytest.mark.parametrize('error', ['offset', 'day', 'name', 'duplicate', 'short'])
def test_refuse_incompatible_components(tmp_path, monkeypatch, error):
    report = replay(tmp_path, monkeypatch)
    shifts = report['marketShift']
    day = shifts['price']['days'][0]
    if error == 'offset':
        shifts['offsets'].reverse()
    elif error == 'day':
        day['day'] = DATES[159]
    elif error == 'name':
        day['probabilities'][0].pop(CODES[0])
    elif error == 'duplicate':
        latest = report['schedules'][0]['groups']['price']['days'][0]['latest']
        latest.append(latest[0])
    else:
        day['probabilities'].pop()
    with pytest.raises(ValueError):
        morning_market_rank.compare(report)


def test_composite_reuses_one_panel_and_leaves_both_controls_untouched(tmp_path, monkeypatch):
    panel = synthetic(164)
    panel.price_turnover = [dict.fromkeys(CUTOFFS, 1.) for _ in DATES[:163]]
    panel.mornings[:] = .001
    collected = []

    def collect(tape, dates, codes, *, include_turnover):
        collected.append(include_turnover)
        return panel

    monkeypatch.setattr(morning_scan_panel, 'collect', collect)
    path = tmp_path / 'replay.db'
    sqlite3.connect(path).close()
    args = (path, CODES, date.fromisoformat(DATES[0]), date.fromisoformat(DATES[163]))
    with pytest.raises(ValueError, match='directory'):
        cli.evaluate(*args, market_rank=True)
    control = cli.evaluate(*args, intraday_rank=True, market_packages=tmp_path)
    combined = cli.evaluate(*args, market_rank=True, market_packages=tmp_path)
    assert collected == [True, True]
    assert '市场调整 → 组合' in cli.markdown(combined)
    assert combined.pop('marketRank')['volume']['summary']['price']['marketRank'] is None
    assert combined == control
