from copy import deepcopy
from datetime import date
import json
import sqlite3

import numpy as np
import pytest

from finscope_market_data.overnight import morning_intraday_replay, morning_peer_features, morning_peer_replay as peer
from finscope_market_data.overnight import morning_scan_replay
from finscope_market_data.overnight.tail_selection import CUTOFFS
from test_overnight_morning_scan import CODES, DATES, cli, synthetic


def sample():
    panel = synthetic(166)
    panel.mornings[:] = np.random.default_rng(20).normal(scale=.02, size=panel.mornings.shape)
    panel.prices[160, 0] = np.nan
    panel.lists['price'][160]['14:45'].pop(0)
    panel.lists['volume'] = deepcopy(panel.lists['price'])
    panel.lists['volume'][160]['14:45'] = []
    row = [11., 1.e9, 10., 10.1, 9.8, 10.05, 1.e7, 10.08, 3.e7]
    prefix = {c: np.tile(row, (*panel.prices.shape, 1)) for c in CUTOFFS}
    return panel, prefix


def reference(panel):
    report = morning_scan_replay.compare(panel)
    report['intradayRank'] = morning_intraday_replay.compare(panel, report)
    return report


def test_peer_model_reuses_scores_across_scans_and_cannot_see_future_prices():
    panel, prefix = sample()
    report = reference(panel)
    original = deepcopy(report)
    first = peer.compare(panel, prefix, report)
    assert report == original
    assert first['eligible'] is first['prospective'] is False
    assert len(first['columns']) == len(morning_peer_features.COLUMNS)
    assert json.loads(json.dumps(first, allow_nan=False)) == first
    assert all(fit['lastOutcome'] < fit['asOf'] for fit in first['schedules'][0]['fits'])
    assert first['price']['days'][0]['scores'][0][CODES[0]] == first['volume']['days'][0]['scores'][0][CODES[0]]
    assert first['price']['days'][1] == first['volume']['days'][1]
    for name in ('peer', 'vsRank'):
        price = first['price']['summary']['price'][name]['primary']
        assert price['forecasts'] == 5 * len(CODES)
        assert price['samples'] == price['forecasts'] - 1
        assert price['gain'] == price['hitGain'] - price['falseCallGain']
        assert price['hitGain'] + price['falseCallGain'] + price['missingAdded'] == price['missingRemoved']
    panel.prices[159:] = -panel.prices[159:]
    panel.mornings[161:] = 0.
    prefix['14:30'][161:] = 1.
    later = peer.compare(panel, prefix, reference(panel))
    assert later['price']['days'][0] == first['price']['days'][0]


def test_bad_calendar_or_misaligned_intraday_comparison_cannot_be_scored():
    panel, prefix = sample()
    report = reference(panel)
    report['intradayRank']['offsets'] = [1]
    with pytest.raises(ValueError, match='Incompatible'):
        peer.compare(panel, prefix, report)
    report['intradayRank']['offsets'] = [0]
    report['schedules'][0]['fits'][0]['asOf'] = DATES[159]
    with pytest.raises(ValueError, match='re-fit dates'):
        peer.compare(panel, prefix, report)
    step = report['intradayRank']['price']['days'][0]
    step['day'] = DATES[161]
    with pytest.raises(ValueError, match='comparison dates'):
        peer._reference(report, 'price')
    step['day'] = DATES[160]
    del step['probabilities'][0][CODES[0]]
    with pytest.raises(ValueError, match='comparison lists'):
        peer._reference(report, 'price')


def test_cli_peer_flag_is_opt_in_and_keeps_parent_comparisons(tmp_path, monkeypatch):
    panel, prefix = sample()
    path = tmp_path / 'local.db'
    sqlite3.connect(path).close()
    start = date.fromisoformat(DATES[0])
    end = date.fromisoformat(DATES[165])
    monkeypatch.setattr(cli.morning_scan_panel, 'collect', lambda *args, **kwargs: panel)
    monkeypatch.setattr(morning_peer_features, 'collect', lambda *args, **kwargs: (panel, prefix))
    baseline = cli.evaluate(path, CODES, start, end, intraday_rank=True)
    assert 'peerRank' not in baseline
    trial = cli.evaluate(path, CODES, start, end, peer_rank=True)
    assert {k: v for k, v in trial.items() if k != 'peerRank'} == baseline
    assert '原版 → 同日相对排序' in cli.markdown(trial)
    assert '盘中排序 → 同日相对排序' in cli.markdown(trial)
    assert path.stat().st_size == 0
