from copy import deepcopy
import gzip
import json

import numpy as np
import pytest

from finscope_market_data.overnight import continuation, continuation_evidence as evidence
from finscope_market_data.overnight import morning_move as model, tail_selection_review as review
from test_overnight_continuation import sample_panel

THROUGH = '2026-12-11T15:00:00'


def panel():
    data = sample_panel()
    for row in data['directionRows']:
        row.update(trainingEligible=True, actionsVerified=True, actionAffected=False)
    opening = [{**row, 'target': 'OPEN', 'exitAt': row['exitAt'][:10] + 'T09:35:00', 'actualNetReturn': -.002}
               for row in data['tradeRows']]
    return {'tradeRows': opening + data['tradeRows'], 'directionRows': data['directionRows']}


def test_weekly_reader_preserves_old_targets_and_matches_only_verified_half_hours():
    data = panel()
    raw = gzip.compress(json.dumps(data, separators=(',', ':')).encode())
    size = len(data['directionRows'])
    assert len(evidence.training_panel(raw, False)['tradeRows']) == size
    assert evidence.training_panel(raw, False, include_open=True) == data
    assert model.samples(evidence.training_panel(raw, False), THROUGH) is None
    trades, directions = data['tradeRows'], data['directionRows']
    directions[0].pop('actionsVerified')
    directions[1]['actionAffected'] = True
    directions[2]['trainingEligible'] = False
    trades[3]['features'] = [0.] * len(trades[3]['features'])
    trades[4]['exitAt'] = trades[4]['exitAt'].replace('09:35', '09:40')
    trades[5 + size]['actualNetReturn'] = float('nan')
    trades[6]['actualNetReturn'] = trades[6 + size]['actualNetReturn']
    directions[7]['actualReturn'] = 1.e6
    moves = model.samples(data, THROUGH)[3]
    assert len(moves) == size - 6 and moves[0] == 0.
    assert moves[1] == pytest.approx(trades[7 + size]['actualNetReturn'] + .002)
    trades.append(trades[7])
    with pytest.raises(ValueError, match='Duplicate trade'):
        model.samples(data, THROUGH)


def test_calibration_and_diagnostic_cannot_learn_future_outcomes():
    data = panel()
    assert model.train(data, '2026-03-01') is None
    result = model.train(data, THROUGH)
    audit = result['audit']
    assert audit['trainingThrough'] < audit['calibrationStart'] < audit['calibrationThrough'] < THROUGH
    test = audit['diagnostic']
    assert test['calibrationThrough'] < test['start'] and test['samples'] == 600
    assert test['mae'] < test['flatMae'] and test['hit'] > .85
    sample = model.samples(data, THROUGH)
    prior = model.fit(sample, test['start'])
    future = sample[1] >= test['start']
    sample[2][future] = 100.
    sample[3][future] = .50
    after = model.fit(sample, test['start'])
    assert prior['audit'] == after['audit']
    x = sample[2][:20]
    np.testing.assert_array_equal(model.forecast(prior, x), model.forecast(after, x))
    prior['audit']['slope'] = 0.
    p, low, mid, high = model.forecast(prior, x)
    assert (p == .5).all() and (mid == 0).all() and (low <= mid).all() and (high >= mid).all()
    assert model.interval_score(.01, -.01, .02) == pytest.approx(.03)
    assert model.interval_score(-.02, -.01, .02) == pytest.approx(.13)


def test_partial_prediction_is_bound_to_original_report_cost_and_prior_week():
    data = panel()
    source = {'createdAt': '2026-12-13T10:00:00', 'labelsThrough': THROUGH,
              'artifactId': 'w1', 'profile': 'TAIL_ENTRY|14:30|20'}
    calibration = {'asOf': '2026-12-14T14:30:00', 'fingerprint': 'cal',
                   'rows': [{'code': 'A', 'reportId': '1'}, {'code': 'B', 'reportId': '2'}]}
    vectors = {'2': data['directionRows'][1]['features']}
    value = model.predict(model.train(data, THROUGH), source, calibration, vectors)
    assert [r['code'] for r in value['rows']] == ['B']
    study = {'tailCalibration': calibration, 'morningMove': value,
             'continuation': {**source, 'version': continuation.VERSION}}
    key = '2026-12-14', '14:30'
    assert evidence.morning_matches(study, key, 20)
    assert not evidence.morning_matches(study, key, 10)
    assert not evidence.morning_matches(study, (key[0], '14:45'), 20)
    assert not evidence.morning_matches({**study, 'continuation': None}, key, 20)
    study['continuation']['artifactId'] = 'w2'
    assert not evidence.morning_matches(study, key, 20)
    for changes in ({'calibrationId': 'other'}, {'createdAt': calibration['asOf']},
                    {'trainingThrough': value['calibrationStart']},
                    {'rows': [{**value['rows'][0], 'reportId': '1'}]},
                    {'rows': [{**value['rows'][0], 'p10': 10.}]}):
        changed = {**value, **changes}
        changed.pop('fingerprint')
        assert not model.valid({**changed, 'fingerprint': model.digest(changed)}, calibration)
    value['rows'][0]['probability'] = .1
    assert not model.valid(value, calibration)


def test_summary_compares_paired_stocks_equal_dates_and_reports_incomplete_outcomes():
    row = {'code': 'A', 'actualOpen': -.002, 'actual': -.002, 'increment': .01, 'opening': -.002,
           'expected': .008, 'morning': {'probability': .3, 'median': 0., 'baseUp': .5, 'p10': -.01,
                                         'p90': .01, 'control': {'p10': -.02, 'p90': .02}}}
    old = deepcopy(row)
    old.pop('morning')
    legacy = {'calibration': [old]}
    assert not review.morning_summary([legacy])
    first = {'morningId': '1', 'uncheckedActions': ['X'],
             'calibration': [row, {**row, 'code': 'B'}, {**row, 'code': 'X'}, {**row, 'actualOpen': None}, old]}
    second = {'morningId': '2', 'calibration': [{**row, 'actual': .038}]}
    stats = review.morning_summary([first, second, legacy])['morning']
    assert stats['forecasts'] == 5 and stats['candidates'] == 7 and stats['samples'] == 3
    assert stats['unchecked'] == stats['missing'] == 1
    assert stats['correct'] == 2 and stats['oldCorrect'] == stats['up'] == 1
    assert stats['mae'] == pytest.approx(.02) and stats['coverage'] == .5
    assert stats['gainWithoutBest'] == pytest.approx(-.01)
    assert stats['brier'] == pytest.approx((.3 ** 2 + .7 ** 2) / 2)
