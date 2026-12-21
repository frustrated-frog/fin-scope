from copy import deepcopy
import json

from finscope_market_data.overnight import tail_calibration as model, tail_selection_review as review
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.v2_evaluation import selection_board
from finscope_market_data.overnight.v2_ranking import study, training_groups
from test_overnight_selection import KEY, NOW, sample


def cohort():
    data, live = sample()
    for group in data.values():
        for r in group:
            r['entryPrices'] = {'OPEN': 10., model.TARGET: 10.}
            r['forecasts'] = {'OPEN': {'DAILY_MINUTE': int(r['code']) / 1000},
                              model.TARGET: {'DAILY_MINUTE': int(r['code']) / 500}}
    for r in live:
        r['forecasts'] = deepcopy(data['2026-09-01', KEY[1]][int(r['code'])]['forecasts'])
    return data, live


def forecast(data, live):
    groups = training_groups(data, NOW, model.TARGET, 20)
    return model.predict(groups, NOW, live, 20)


def test_daily_source_alone_and_neutral_prior_do_not_depend_on_future_or_order():
    data, live = cohort()
    result = forecast(data, live)
    assert model.matches(result, KEY, live, 20)
    assert result['sourceDays'] == {'JOINT': 0, 'DAILY_MINUTE': 8}
    assert result['days'] == 8 and result['samples'] == 80 and result['through'] < NOW.isoformat()
    assert result['rows'][0]['expected'] < result['rows'][-1]['expected']
    for r in live:
        r.pop('labels')
        r['up'] = .99
    for r in data['2026-09-09', '14:30']:
        r['labels'][model.TARGET] = (NOW.isoformat(), 100.)
    assert result == forecast(data, live[::-1])
    assert not forecast(data, live[:5])
    assert json.dumps(result, allow_nan=False)


def test_zero_gross_move_charges_cost_once_and_never_joins_revised_or_late_entries():
    data, live = cohort()
    for group in data.values():
        for r in group:
            for field in ('OPEN', model.TARGET):
                r['labels'][field] = (r['labels'][field][0], -.002)
    result = forecast(data, live)
    assert all(r['opening'] == r['expected'] == -.002 and r['increment'] == 0. for r in result['rows'])
    first = data['2026-09-01', KEY[1]]
    first[0]['entryPrices']['OPEN'] = 10.1
    first[1]['labels']['OPEN'] = (NOW.isoformat(), 100.)
    first[2]['entryPrices'].pop('OPEN')
    first[3]['actionKnownAt'] = '2026-09-10T10:00:00'
    assert forecast(data, live)['samples'] == 76
    first[4]['costBps'] = 10
    assert forecast(data, live) is None


def test_live_board_requires_complete_unchanged_inputs_and_valid_training_time():
    data, live = cohort()
    shadow = study(data, NOW, live, 20)
    value = shadow['tailCalibration']
    shadow.update(origin='FORWARD', computedAt='2026-09-10T14:31:00')
    results = [{'instrumentCode': r['code'], 'reportId': r['reportId'], 'evidenceKind': 'FORWARD',
                'projections': r['forecasts'], 'costBps': 20,
                'direction': {'target': TARGET, 'upProbability': .43, 'selectedModel': 'PRIOR'}} for r in live]
    job = {'key': '2026-09-10|TAIL|14:30', 'signalDate': KEY[0], 'cutoff': KEY[1], 'phase': 'PREDICT',
           'mode': 'TAIL_ENTRY', 'results': results, 'shadowStudy': shadow,
           'snapshotAt': '2026-09-10T14:22:00', 'finishedAt': '2026-09-10T14:32:00'}
    assert selection_board(None, job, NOW.replace(hour=16))['calibration'] == value
    assert not model.matches(value, KEY, live[:-1], 20)
    assert not model.matches(value, KEY, live, 10)
    assert not model.matches(value, (KEY[0], '14:45'), live, 20)
    assert not model.matches(value, KEY, [{**live[0], 'scanChange': 5.}, *live[1:]], 20)
    late = {**value, 'through': NOW.isoformat()}
    late['fingerprint'] = model.digest({k: v for k, v in late.items() if k != 'fingerprint'})
    assert not model.matches(late, KEY, live, 20)
    value['rows'][0]['increment'] += .02
    board = selection_board(None, job, NOW.replace(hour=16))
    assert 'calibration' not in board and board['forecast'] == shadow['selection']
    shadow['computedAt'] = '2026-09-10T14:35:00'
    assert selection_board(None, job, NOW.replace(hour=16)) is None


def test_pending_and_repriced_opens_never_replace_a_pick_or_create_an_increment(monkeypatch):
    data, live = cohort()
    shadow = study(data, NOW, live, 20)
    ref = [{'code': r['code'], 'reportId': r['reportId'], 'expected': r['forecasts']['10:00']['DAILY_MINUTE']}
           for r in reversed(live)]
    monkeypatch.setattr(review, 'reference', lambda *args: ('DAILY_MINUTE', ref))
    monkeypatch.setattr(review, 'settlement_changes', lambda *args: {})
    monkeypatch.setattr(review, 'missing_reason',
                        lambda db, row, day, through: 'EX_DATE' if row.get('actionKnownAt') else 'NOT_DUE')
    for r in live:
        r.update(labels={}, entryPrices={'OPEN': 10., '10:00': 10.})
    entry = {'day': KEY[0], 'cutoff': KEY[1], 'study': shadow}
    review.attach(None, entry, live, NOW)
    window = entry['selectionReview']
    pair = window['pairs']['calibration']
    planned = deepcopy(pair['lists'])
    assert pair['status'] == 'OPEN' and not review.calibration_summary([window])['calibration']['samples']
    for r in live:
        r['labels'] = {'OPEN': ('at', .01), '10:00': ('at', .1 if r['code'] == '0' else -.005)}
    live[0]['entryPrices']['OPEN'] = 10.1
    review.join_outcomes(None, window, live, NOW)
    result = review.calibration_summary([window])['calibration']
    assert result['samples'] == 10 and result['legSamples'] == 9 and result['top']['paired'] == 1
    miss = review.detail(window)['calibration']['miss']
    assert miss['code'] == '0' and miss['originalRank'] == 10 and miss['actualOpen'] is None
    live[-1]['actionKnownAt'] = '2026-09-10T09:00:00'
    review.join_outcomes(None, window, live, NOW)
    assert pair['lists'] == planned and pair['status'] == 'OPEN' and 'metrics' not in pair
    assert review.calibration_summary([window])['calibration']['samples'] == 9


def test_experiment_errors_leave_original_forecasts_unchanged(monkeypatch):
    data, live = cohort()
    control = study(data, NOW, live, 20)
    def fail(*args):
        raise ValueError('bad calibration')
    monkeypatch.setattr(model, 'predict', fail)
    result = study(data, NOW, live, 20)
    assert result['tailCalibrationError'] == 'ValueError' and 'tailCalibration' not in result
    assert result['selection'] == control['selection']


def test_mae_is_day_balanced_across_identical_rows_and_excludes_missing_targets():
    def entry(actual):
        return {'original': .04, 'joint': .03, 'expected': .01, 'control': .02,
                'actual': actual, 'actualOpen': None}

    pending = {'pairs': {'calibration': {'status': 'OPEN'}}}
    windows = [{**pending, 'calibration': [entry(.04)] * 8},
               {**pending, 'calibration': [entry(-.04), entry(None)]}]
    score = review.calibration_summary(windows)['calibration']
    assert score['samples'] == 9 and score['days'] == 2 and score['top']['paired'] == 0
    assert score['legSamples'] == 0 and 'opening' not in score
    assert round(score['original'], 6) == round(score['expected'], 6) == .04
    assert review.calibration_summary([{}]) == {}
