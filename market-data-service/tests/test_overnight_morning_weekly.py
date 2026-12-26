from datetime import date
import gzip
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from finscope_market_data.overnight import morning_intraday_replay, morning_market_rank, morning_market_replay
from finscope_market_data.overnight import morning_move, morning_peer_replay, morning_scan_replay
from finscope_market_data.overnight import morning_weekly_review as weekly, opening_scan_replay
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS
from test_overnight_morning_peer_replay import sample
from test_overnight_morning_scan import CODES

spec = importlib.util.spec_from_file_location(
    'weekly_cli', Path(__file__).parents[1] / 'scripts/audit_morning_weekly.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.fixture(scope='module')
def source(tmp_path_factory):
    panel, prefix = sample()
    dates = list(opening_scan_replay.sessions(date(2024, 1, 16), date(2024, 9, 23)))
    panel.dates = np.asarray(dates)
    panel.price_turnover = [dict.fromkeys(CUTOFFS, i + 1.) for i in range(len(dates) - 1)]
    for cut in CUTOFFS:
        panel.x[cut][:, :, 0] = np.arange(len(CODES))
        for i in range(160, 165):
            picks = [dict(code=c) for c in CODES[:12]]
            panel.lists['price'][i][cut] = picks
            panel.lists['volume'][i][cut] = picks if i >= 162 else []

    def fit(data, before):
        start = dates.index(before)
        return dict(delta=start / 1.e6, audit=dict(trainingDays=90, calibrationDays=35,
                    trainingThrough=dates[start - 37], calibrationStart=dates[start - 36],
                    calibrationThrough=dates[start - 1]))

    def forecast(model, x):
        return (np.where(x[:, 0] >= 6, .53, .48) + x[:, 0] / 1.e5 + model['delta'],)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(morning_move, 'fit', fit)
        patch.setattr(morning_move, 'forecast', forecast)
        patch.setattr(morning_market_replay, '_previous', lambda directory, day: (1., 'a' * 64))
        report = morning_scan_replay.compare(panel, all_offsets=True)
        report['intradayRank'] = morning_intraday_replay.compare(panel, report)
        report['marketShift'] = morning_market_replay.compare(panel, report, tmp_path_factory.mktemp('packages'))
        report['marketRank'] = morning_market_rank.compare(report)
        report['peerRank'] = morning_peer_replay.compare(panel, prefix, report)
    report['source'] = dict(first=dates[0], last=dates[-1], sessions=dates, listsId=digest(panel.lists))
    return json.dumps(report, allow_nan=False).encode()


def test_selects_the_first_session_including_partial_week_and_holiday(source):
    report = json.loads(source)
    result = weekly.audit(report)
    assert result['origin'] == 'REPLAY' and result['eligible'] is result['prospective'] is False
    assert [r['asOf'] for r in result['plan']] == ['2024-09-09'] * 2 + ['2024-09-18'] * 3
    assert [r['offset'] for r in result['plan']] == [17, 17, 2, 2, 2]
    assert result['plan'][1]['targetDay'] == '2024-09-18'
    for mode, data in result['modes'].items():
        for j, entry in enumerate(data['days']):
            offset = result['plan'][j]['offset']
            expected = report['schedules'][offset]['groups'][mode]['days'][j]
            values = entry['probabilities']
            assert values['base'] == {r['code']: r['base'] for r in expected['latest']}
            assert values['peer'] == report['peerRank'][mode]['days'][j]['probabilities'][offset]
    assert json.loads(source) == report


def test_count_limit_survives_week_change_missing_price_and_offset_switch(source):
    report = json.loads(source)
    # Saved market decisions reflect 20 other histories and must never enter this balance.
    for key in ('marketShift', 'marketRank'):
        for row in report[key]['price']['days']:
            row['probabilities'] = []
    modes = weekly.audit(report)['modes']
    price = modes['price']
    assert [d['difference'] for d in price['days']] == [6, 12, 18, 18, 18]
    assert [d['difference'] for d in modes['volume']['days']] == [0, 0, 6, 12, 18]
    assert price['days'][3]['status'] == 'COUNT_LIMIT'
    for row in price['days']:
        calls = row['probabilities']
        assert sorted(calls['marketRank'].values()) == sorted(calls['market'].values())
    result = price['summary']['price']['market']
    assert (result['forecasts'], result['samples'], result['missingAdded']) == (60, 59, 1)
    assert result['worst'] == result['gain'] - 1
    assert result['gain'] == result['hitGain'] - result['falseCallGain']


def test_outcome_reversal_does_not_change_decisions_or_training_dates(source):
    report = json.loads(source)
    original = weekly.audit(report)
    for run in report['schedules']:
        for day in run['groups']['price']['days']:
            for row in day['latest']:
                if row['price'] is not None:
                    row['price'] = not row['price']
    changed = weekly.audit(report)
    assert original['plan'] == changed['plan']
    for mode, entry in original['modes'].items():
        assert entry['days'] == changed['modes'][mode]['days']
    a, b = [r['modes']['price']['summary'] for r in (original, changed)]
    assert a['trade'] == b['trade']
    assert a['price']['market']['gain'] == -b['price']['market']['gain']


def test_missing_context_and_plain_replay_are_not_silently_excluded(source):
    report = json.loads(source)
    report['marketShift']['contexts']['2024-09-12'].update(breadth=None, packageId=None)
    first = weekly.audit(report)['modes']['price']['days'][0]
    assert first['status'] == 'MISSING_CONTEXT'
    assert first['probabilities']['market'] == first['probabilities']['base']
    for key in ('marketRank', 'peerRank', 'intradayRank', 'marketShift'):
        report.pop(key)
    assert set(weekly.audit(report)['comparisons']) == {'pool', 'refresh'}


@pytest.mark.parametrize('corrupt', [
    lambda r: r.update(prospective=True),
    lambda r: r['source']['sessions'].pop(100),
    lambda r: r['source'].update(listsId='invalid'),
    lambda r: r['schedules'].pop(),
    lambda r: r['schedules'][5].update(offset=4),
    lambda r: r['schedules'][17]['fits'][1].update(cutoff='14:30'),
    lambda r: r['schedules'][17]['fits'][0]['audit'].update(calibrationThrough='2024-09-09'),
    lambda r: r['peerRank']['schedules'][17]['fits'][1].update(lastOutcome='2024-09-09'),
    lambda r: r['intradayRank']['price']['days'][1].update(day='2024-09-18'),
    lambda r: r['peerRank']['price']['days'][0]['scores'][17].pop(CODES[0]),
    lambda r: r['marketShift']['contexts']['2024-09-12'].update(previous='2024-09-12'),
    lambda r: r['marketShift']['turnover'][160].update({'14:45': 1.}),
    lambda r: r['schedules'][0]['groups']['price']['days'][0]['latest'][0].update(price=True),
    lambda r: r['schedules'][0]['groups']['price']['days'][0]['issued'].reverse(),
    lambda r: r['schedules'][17]['groups']['price']['days'][0]['issued'][0].update(trial=.99),
    lambda r: r['schedules'][9]['groups']['price']['days'][0]['issued'][0].update(base=None),
    lambda r: r['schedules'][8]['groups']['price']['days'][1].update(targetDay='2024-09-16'),
])
def test_rejects_misaligned_or_unverifiable_inputs(source, corrupt):
    report = json.loads(source)
    corrupt(report)
    with pytest.raises(ValueError):
        weekly.audit(report)


def test_cli_same_uncompressed_identity_and_no_overwrite(tmp_path, source, monkeypatch):
    path = tmp_path / 'morning-scan.json.gz'
    path.write_bytes(gzip.compress(source))
    output = tmp_path / 'weekly.json'
    monkeypatch.setattr(sys, 'argv', ['audit', '--replay', str(path), '--output', str(output)])
    cli.main()
    first = output.read_bytes()
    with pytest.raises(FileExistsError):
        cli.main()
    assert output.read_bytes() == first
    raw = tmp_path / 'morning-scan.json'
    raw.write_bytes(source)
    assert json.loads(first) == cli.evaluate(raw)
    assert json.loads(first)['replayId'] == sha256(source).hexdigest()
