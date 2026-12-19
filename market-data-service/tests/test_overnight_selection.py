from copy import deepcopy
from datetime import datetime
import json

import pytest

from finscope_market_data.overnight import tail_selection as model
from finscope_market_data.overnight.v2_evaluation import frozen
from finscope_market_data.overnight.v2_ranking import study
from test_overnight_automation import flow
from test_overnight_v2 import panel

NOW = datetime(2026, 9, 10, 14, 30)
KEY = ('2026-09-10', '14:30')


def sample():
    data = panel()
    for group in data.values():
        for r in group:
            r['labels'][model.TARGET] = r['labels']['OPEN']
            r['forecasts'][model.TARGET] = r['forecasts']['OPEN']
    live = deepcopy(data['2026-09-09', '14:30'])
    for r in live:
        r.update(priorOnly=True, up=.43)
    return data, live


def test_midrank_and_tie_break_do_not_manufacture_stock_specific_information():
    values = [('b', 3, .1), ('c', 2, .3), ('d', 1, .2), ('a', 1, .2)]
    rows = [{'code': c, 'returnSignal': m, 'profitSignal': p} for c, m, p in values]
    ordered = model.ranked(rows)
    assert ordered == model.ranked(rows[::-1])
    assert [(r['code'], r['rank'], r['points']) for r in ordered] == [
        ('c', 1, 5), ('b', 2, 6), ('a', 3, 9.5), ('d', 3, 9.5)]
    ordered = model.ranked(rows[:3])
    assert ordered[0]['points'] == ordered[1]['points'] and ordered[0]['code'] == 'c'


def test_empirical_shift_weights_days_not_symbols_and_treats_zero_as_no_profit():
    groups = [[(None, 0., None)], [(None, -.02, None)] * 3]
    raw = {'returnSignal': -.01, 'rawExpected': .01, 'profitSignal': .4, 'rawLoss': .3}
    point, = model.adjusted([raw], groups)
    # Half the pooled mass is exactly zero. Mirroring the rest gives +/- 2% equal weights.
    assert point['profit'] == pytest.approx((.4 + .8 * .25) / 2)
    assert point['loss'] == pytest.approx((.3 + .8 * .25 + .2 * .5) / 2)
    assert point['expected'] == pytest.approx((.01 - .2 * .01) / 2)
    good, bad = model.adjusted([{**raw, 'returnSignal': .02}, {**raw, 'returnSignal': -.04}], groups)
    assert good['profit'] > bad['profit'] and good['loss'] < bad['loss']


def test_predict_ignores_live_outcomes_late_data_and_constant_close_priors():
    data, live = sample()
    result = study(data, NOW, live, 20)
    value = result['selection']
    assert value['days'] == 8 and value['through'] < NOW.isoformat()
    assert model.matches(result, live, KEY)
    assert all(r['priorOnly'] and 0 <= r['profit'] <= 1 - r['loss'] + 1e-10 for r in value['rows'])
    assert value['rows'][0]['code'] != '0'
    for r in live:
        r.pop('labels')
        r['up'] = .98
    for r in data['2026-09-09', '14:30']:
        r['labels']['10:00'] = NOW.isoformat(), 99.
    assert study(data, NOW, live[::-1], 20)['selection'] == value
    assert 'selection' not in study(data, NOW, live, 10)
    assert 'selection' not in study(data, NOW.replace(minute=45), live, 20)
    assert 'selection' not in study(data, NOW, live[:5], 20)
    flat = [{**r, 'features': live[0]['features']} for r in live]
    assert 'selection' not in study(data, NOW, flat, 20)
    holdings = {(day, '15:00'): group[:3] for (day, _), group in data.items()}
    assert 'selection' not in study(holdings, NOW.replace(hour=15, minute=0), live, 20)


def test_separate_version_full_cohort_cost_and_model_inputs_must_match():
    data, live = sample()
    result = study(data, NOW, live, 20)
    value = result['selection']
    assert json.dumps(value, allow_nan=False)
    assert not model.valid(value, KEY, 30)
    assert not model.valid(value, (KEY[0], '14:45'), 20)
    assert not model.matches(result, live[:-1], KEY)
    for fields in [{'code': 'z'}, {'reportId': 'z'}, {'costBps': 30}, {'priorOnly': False}]:
        assert not model.matches(result, [{**live[0], **fields}, *live[1:]], KEY)
    bad = deepcopy(result)
    bad['targets']['10:00']['rows'][0]['expected'] = 1.
    assert not model.matches(bad, live, KEY)
    value['rows'][0]['profit'] = .02
    assert not model.valid(value, KEY, 20)


def test_selection_cannot_disable_other_studies(monkeypatch):
    data, live = sample()
    def unavailable(*args):
        raise ValueError()
    monkeypatch.setattr(model, 'predict', unavailable)
    result = study(data, NOW, live, 20)
    assert 'selection' not in result and result['selectionError'] == 'ValueError'
    assert result['distribution'] and result['targets']['10:00']['rows']


def test_late_selection_does_not_become_a_forward_observation(flow):
    auto, _, _, _ = flow
    data, live = sample()
    shadow = study(data, NOW, live, 20)
    shadow.update(origin='FORWARD', computedAt='2026-09-10T14:35:00')
    job = auto.store.claim('2026-09-10|TAIL|14:30', NOW, {'phase': 'PREDICT', 'signalDate': KEY[0],
            'cutoff': KEY[1], 'mode': 'TAIL_ENTRY'})
    auto.store.finish(job, NOW.replace(minute=35), status='COMPLETED', shadowStudy=shadow)
    with auto.service.store.connect() as db:
        assert 'selection' not in frozen(db, NOW.replace(hour=16))[KEY]
