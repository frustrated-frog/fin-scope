import json

import numpy as np
import pytest

from finscope_market_data.overnight import morning_move, morning_pairwise as ranker, morning_rank_replay
from finscope_market_data.overnight import morning_scan_replay as replay
from test_overnight_morning_scan import CODES, DATES, cli, synthetic


def test_last_issuable_cutoff_and_ranks_are_fixed_before_any_exit_filter():
    panel = synthetic(9)
    for cut in panel.x:
        panel.x[cut][0, :, 0] = np.arange(20)
    panel.x['14:45'][0, 0] = np.nan
    panel.x['14:45'][0, 1, 0] = 0
    panel.x['14:30'][0, 2, 0] = 1000
    panel.moves['14:45'][0] = 0.
    panel.moves['14:45'][0, 1] = np.nan
    panel.moves['14:30'][0, 1] = .02
    panel.moves['14:30'][0, 0] = .01
    keys, features = ranker.ranked_inputs(panel, 'price', 0)
    assert keys == [(c, '14:30' if i == 0 else '14:45') for i, c in enumerate(CODES)]
    assert features[0, 0] == features[1, 0] == pytest.approx((1 / 20 - .5) * np.sqrt(12))
    assert features[2, 0] == pytest.approx((2.5 / 20 - .5) * np.sqrt(12))
    # The late missing outcome stays missing. One rise against eighteen flats remains.
    pairs = ranker.differences(panel, 0, keys, features)
    np.testing.assert_allclose(pairs, features[0] - features[2:])
    panel.moves['14:30'][0, 0] = 0.
    assert ranker.differences(panel, 0, keys, features) is None
    assert ranker.ranked_inputs(panel, 'volume', 0) == ([], None)


def test_training_days_are_equally_weighted_and_the_last_signal_is_embargoed():
    blocks = [np.array([[1., 2.], [.2, 1.]]) for _ in range(60)]
    blocks[0] = np.array([[-1., -2.]])
    assert 'coefficients' not in ranker.fit(DATES, blocks, 0, 60)
    initial = ranker.fit(DATES, blocks, 0, 61)
    assert initial['through'] == DATES[60] < initial['asOf'] and initial['days'] == 60
    assert initial['pairs'] == 119
    blocks[0] = np.tile(blocks[0], (50, 1))
    blocks.append(np.array([[-100., -100.]]))
    assert ranker.fit(DATES, blocks, 0, 61)['coefficients'] == pytest.approx(initial['coefficients'])
    assert ranker.fit(DATES, blocks, 2, 61)['days'] == 58
    with pytest.raises(ValueError, match='boundary'):
        ranker.fit(DATES, blocks, -1, 60)


def test_keep_shrunk_quota_for_ties_small_groups_and_unavailable_models():
    rows = [dict(code=c, cutoff='14:45', trial=p) for c, p in zip(CODES[:6], [.501, .55, .50, .3, .36, .46])]
    keys = [(r['code'], r['cutoff']) for r in rows]
    inputs = keys, np.arange(6).reshape(-1, 1)
    model = {'coefficients': [1.]}
    before = set(CODES[:2])
    assert ranker.choose(rows, inputs, model)[:2] == (set(CODES[4:6]), 'RANKED')
    assert ranker.choose(rows, inputs, {})[:2] == (before, 'UNTRAINED')
    assert ranker.choose(rows[:5], (keys[:5], inputs[1][:5]), model)[:2] == (before, 'SHORT')
    inputs[1][3] = 4
    assert ranker.choose(rows, inputs, model)[:2] == (before, 'TIED')
    with pytest.raises(ValueError, match='lists differ'):
        ranker.choose(rows[::-1], inputs, model)
    for r in rows:
        r['trial'] = .5
    assert ranker.choose(rows, inputs, model)[0] == set()


def test_missing_names_occupy_slots_and_only_swapped_unknowns_affect_bounds():
    rows = [dict(code=c, trade=y) for c, y in zip(CODES[:5], [None, None, True, False, True])]
    before = set(CODES[:3])
    after = {CODES[0], CODES[3], CODES[4]}
    v = morning_rank_replay._measure(rows, before, after, 'trade')
    assert v['baseMissing'] == 2 and v['trialMissing'] == 1
    assert v['baseHits'] == 1 and v['baseCorrect'] == 2
    assert v['hitGain'] == 0 and v['falseCallGain'] == 1 and v['gain'] == -1
    assert v['lower'] == -1 and v['upper'] == 0 and v['worst'] == -2


def test_pairwise_replay_uses_only_past_labels_and_keeps_native_predictions(monkeypatch):
    panel = synthetic(183)

    def fake_fit(data, before):
        return {'audit': dict(trainingThrough=data[0][0], calibrationStart=data[0][-2], calibrationThrough=data[1][-1])}

    monkeypatch.setattr(morning_move, 'fit', fake_fit)
    monkeypatch.setattr(morning_move, 'forecast', lambda model, x: (np.where(x[:, 0] > 0, .62, .38),))
    report = replay.compare(panel, all_offsets=True)
    original = json.dumps(report, allow_nan=False)
    result = morning_rank_replay.compare(panel, report)
    assert original == json.dumps(report, allow_nan=False)
    assert not result['prospective'] and not result['eligible']
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result['volume']['summary']['trade']['samples'] == 0
    runs = result['price']['schedules']
    assert len(runs) == 20 and runs[1]['fits'][0]['asOf'] == DATES[141]
    for r in runs:
        for m in r['fits']:
            assert m['through'] < m['asOf']
        assert len(r['days']) == 22
        for d in r['days']:
            assert len(d['added']) == len(d['removed']) <= d['slots']
    s = result['price']['summary']['trade']
    assert s['samples'] == 22 * len(CODES) and len(s['gainBlockInterval95']) == 2
    assert s['mean']['baseCorrect'] == report['summary']['price']['trade']['meanTrial']
    assert s['mean']['gain'] == pytest.approx(2 * s['mean']['hitGain'])
    source = dict(first=DATES[0], last=DATES[182], counts=CODES)
    assert '成对排序' not in cli.markdown(dict(report, source=source))
    assert '成对排序' in cli.markdown(dict(report, source=source, pairwise=result))
    for cut in panel.moves:
        panel.moves[cut][159:] *= -1
        panel.x[cut][161:] *= -1
    updated = morning_rank_replay.compare(panel, replay.compare(panel))['price']['schedules'][0]
    assert updated['fits'][0] == runs[0]['fits'][0]
    for field in ['slots', 'scores', 'added', 'removed']:
        assert updated['days'][0][field] == runs[0]['days'][0][field]
