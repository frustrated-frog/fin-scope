from copy import deepcopy
import json

import pytest

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.overnight import pool_adaptive, pool_fusion, pool_risk_job
from test_overnight_automation import flow
from test_overnight_pool_adaptive import fixture
from test_overnight_pool_risk import AS_OF, DECISION
from test_overnight_pool_trial import DAY, SLOT, THROUGH, scan


def example(monkeypatch):
    window, sample, training, contexts = fixture(monkeypatch)
    result = pool_adaptive.predict(window, sample, training, contexts)
    for day in training:
        day['files'] = ['a', 'b']
    return window, sample, training, contexts, result


def previous_prediction(window, day, result, regime='BROAD_UP'):
    old = deepcopy(result)
    old['adaptive']['context']['regime'] = regime
    for row in old['rows']:
        row.update(up=.1, down=.5)
    for row in old['adaptive']['scores']['flow']:
        row.update(up=.6, down=.1)
    prior = {**window, 'day': day['day']}
    pool_fusion.attach(prior, old, [], {})
    return prior, old


def test_cold_start_never_counts_a_fallback_as_an_independent_vote(monkeypatch):
    window, _, training, contexts, result = example(monkeypatch)
    peers = contexts[DAY, SLOT]['peers']
    del peers['600000.SH']
    peers['600002.SH'].pop('flowScore')
    pool_fusion.attach(window, result, training, {})
    fit = result['fusion']
    assert fit['days'] == 0 and all(v == .25 for v in fit['weights'].values())
    assert [len(row['models']) for row in fit['rows']] == [2, 4, 3, 4]
    assert 'LIMITED' in fit['rows'][0]['flags']
    assert all(r['equal'] == r['weighted'] == r['calibrated'] for r in fit['rows'])
    assert all(len(arm) == 2 and arm[1] == '600001.SH' for arm in fit['lists'].values())
    assert pool_fusion.compatible(window, result)
    result['fusion']['rows'][0]['weighted']['up'] = .81
    assert not pool_fusion.compatible(window, result)


def test_weights_and_calibration_use_only_mature_same_slot_and_origin(monkeypatch):
    window, _, training, _, result = example(monkeypatch)
    d = training[0]
    d['rows'] = [(code, x, 1) for code, x, _ in d['rows']]
    old_window, old = previous_prediction(window, d, result)
    issued = {}
    pool_fusion.remember(issued, old_window, old)
    fit = pool_fusion.learn(window, result, training, issued)
    assert fit['days'] == 1 and fit['through'] == d['target'] and fit['sameDays'] == 0
    assert fit['weights']['flow'] > fit['weights']['balanced']
    assert fit['shifts']['up'] > 0 and fit['shifts']['down'] < 0
    assert sum(fit['shifts'].values()) == pytest.approx(0.)
    assert sum(fit['weights'].values()) == pytest.approx(1.)
    for modification in ({'target': DAY}, {'slot': '14:45'}, {'known': int(local(AS_OF).timestamp()) * 10**9}):
        assert pool_fusion.learn(window, result, [{**d, **modification}], issued)['days'] == 0
    for change in ({'origin': 'FORWARD'}, {'trial': {'base': ['other']}}):
        assert pool_fusion.learn({**window, **change}, result, training, issued)['days'] == 0
    old['fusion']['version'] = 'older'
    assert pool_fusion.learn(window, result, training, issued)['days'] == 0


def test_same_regime_changes_weights_but_duplicates_within_a_day_do_not(monkeypatch):
    window, _, training, _, result = example(monkeypatch)
    issued = {}
    for day, label in zip(training[:2], (1, -1), strict=True):
        day['rows'] = [(c, x, label) for c, x, _ in day['rows']]
        prior, old = previous_prediction(window, day, result, 'BROAD_UP' if label == 1 else 'BROAD_DOWN')
        pool_fusion.remember(issued, prior, old)
    down = pool_fusion.learn(window, result, training, issued)
    result['adaptive']['context']['regime'] = 'BROAD_UP'
    up = pool_fusion.learn(window, result, training, issued)
    assert down['sameDays'] == up['sameDays'] == 1 and down['days'] == 2
    assert down['weights']['flow'] < up['weights']['flow']
    training[0]['rows'] *= 2
    assert pool_fusion.learn(window, result, training, issued) == up


def test_disagreement_penalty_preserves_probabilities_and_reports_uncertainty(monkeypatch):
    window, _, _, _, result = example(monkeypatch)
    for arm in [result['rows'], *result['adaptive']['scores'].values()]:
        for row in arm:
            row.update(up=.1, down=.4)
        arm[0].update(up=.65, down=.1)
        arm[2].update(up=.45, down=.19)
    result['rows'][0].update(up=.1, down=.4)
    pool_fusion.attach(window, result, [], {})
    study = result['fusion']
    assert study['lists']['calibrated'][0] == '600000.SH'
    assert study['lists']['guarded'][0] == '600002.SH'
    row = study['rows'][0]
    assert row['calibrated'] == row['weighted'] and row['deviation'] > .2
    assert row['flags'] == ['SPLIT', 'WIDE']
    fit = {**study, 'days': 2, 'shifts': {'up': -.1, 'middle': .05, 'down': .05}}
    out = pool_fusion.combine({'balanced': (.05, .91, .04), 'market': (.05, .91, .04)}, fit)
    assert out['calibrated']['up'] == 0 and 0 < out['calibrated']['down'] < 1


def test_live_frozen_weights_are_not_refitted_and_bad_order_only_disables_fusion(flow, monkeypatch):
    auto, now, *_ = flow
    window, sample, training, contexts, result = example(monkeypatch)
    pool_fusion.attach(window, result, training, {})
    auto.scanner.scan = lambda *_: scan()
    auto.tick()
    now[0] = AS_OF
    monkeypatch.setattr(pool_risk_job, 'forecast', lambda *_: result)
    original = auto.store.job(DAY + '|SCAN|' + SLOT)
    pool_risk_job.prepare(auto.store, ['test'], original, DECISION, auto.clock)
    monkeypatch.setattr(pool_fusion, 'learn', lambda *_: pytest.fail('no new fit on read'))
    key = pool_risk_job.job_key(DAY, SLOT)
    with auto.service.store.connect() as db:
        read = pool_risk_job.frozen
        assert read(db, window, sample, THROUGH, contexts[DAY, SLOT]) == result
        record = auto.store.job(key)
        record['risk']['fusion']['lists']['equal'].reverse()
        record['checksum'] = pool_risk_job.pool_risk.digest(record['risk'])
        db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?', (json.dumps(record), key))
        restored = read(db, window, sample, THROUGH, contexts[DAY, SLOT])
        assert 'fusion' not in restored and restored['adaptive'] == result['adaptive']


def test_outcomes_never_enter_mixture_and_unpriced_names_in_any_list_prevent_comparison(monkeypatch):
    from finscope_market_data.overnight import pool_fusion_review, pool_risk_review
    from test_overnight_pool_risk_review import measured

    window, sample, training, _, result = example(monkeypatch)
    pool_fusion.attach(window, result, training, {})
    w = {**measured(), 'risk': result}
    a, b, c, d = sample['rows']
    result['lists']['balanced'] = [a, b]
    result['fusion']['lists'].update(equal=[a, b], weighted=[a, b], calibrated=[c, b], guarded=[d, b])
    frozen = deepcopy(result)
    other = deepcopy(w)
    other['risk']['fusion']['days'] = 1
    other['risk']['fusion']['sameDays'] = 1
    other['rows'][-1].pop('return')
    other['rows'][-1]['missing'] = 'NO_TRADE'
    summary = pool_fusion_review.summary([w, other])
    all_days, updated, cold = summary['groups'][:3]
    assert all_days['paired'] == 1 and all_days['count'] == 7 and all_days['updated'] == 1
    assert updated['scope'] == 'UPDATED' and updated['paired'] == 0 and updated['count'] == 3
    assert 'mean' not in updated['arms']['guarded']
    assert cold['scope'] == 'COLD' and cold['arms']['calibrated']['avoidedDown'] == 1
    assert cold['arms']['guarded']['upBrier'] == cold['arms']['calibrated']['upBrier']
    assert cold['arms']['guarded']['mean'] == pytest.approx(.05)
    assert result == frozen
    shown = pool_risk_review.daily(other)['fusion']
    last = next(r for r in shown['rows'] if r['code'] == d)
    assert last['missing'] == 'NO_TRADE' and last['return'] is None and last['ranks'] == {'guarded': 1}


def test_confidence_audit_uses_only_common_days_and_equal_day_weights():
    from finscope_market_data.overnight.pool_fusion_review import confidence

    flagged = {'calibrated': {'up': 1., 'down': 0.}, 'flags': ['SPLIT']}
    other = {'calibrated': {'up': .5, 'down': .5}, 'flags': []}
    assert confidence([[(flagged, 1)], [(other, 1)]]) == {'days': 0}
    result = confidence([[(flagged, 1)] * 7 + [(other, 0)], [(flagged, -1), (other, 1)], [(flagged, 1)]])
    assert result['days'] == 2 and result['flagged']['count'] == 8
    assert result['flagged']['up'] == result['flagged']['down'] == result['flagged']['error'] == .5
    assert result['other']['error'] == .25 and result['other']['up'] == .5
