from copy import deepcopy
import json

import pytest

from finscope_market_data.overnight import industry_flow, pool_adaptive, pool_environment, pool_risk, pool_risk_job
from test_overnight_automation import flow
from test_overnight_pool_risk import AS_OF, DECISION, signals, training
from test_overnight_pool_trial import DAY, SLOT, THROUGH, scan


def tape():
    codes = [f'60000{i}.SH' for i in range(6)]
    snapshot = {'signalDate': DAY, 'receivedAt': DAY + 'T14:21:50',
                'memberships': [{'industry': f'881{i:03}', 'available_on': DAY, 'codes': codes if i == 0 else []}
                                for i in range(20)]}
    quotes = {c: {'return': .1 if i == 0 else -.02} for i, c in enumerate(codes)}
    prior = {'calculatedAt': '2026-09-18T15:31:00', 'receivedAt': DAY + 'T10:00:00',
             'netInflow': {f'881{i:03}': i - 11 for i in range(20)}}
    return snapshot, quotes, prior


def test_excludes_the_stock_and_handles_weak_coverage_and_ambiguous_membership():
    window, sample = signals()
    snapshot, quotes, prior = tape()
    rows = sample['rows']
    info = pool_environment.describe(window, rows, (snapshot, quotes), prior)
    first = info['peers']['600000.SH']
    assert first['mean'] == pytest.approx(-.02) and first['peers'] == 5
    assert info['regime'] == 'BROAD_DOWN'
    assert first['netInflow'] == -11 and first['flowScore'] == -1.
    assert info['previous'] == '2026-09-18'
    with_gap = deepcopy(prior)
    with_gap['netInflow'].pop('881005')
    assert 'flowScore' not in pool_environment.describe(window, rows, (snapshot, quotes), with_gap)['peers']['600000.SH']
    snapshot['memberships'][1]['codes'] = list(quotes)
    assert 'flowScore' not in pool_environment.describe(window, rows, (snapshot, quotes), prior)['peers']['600000.SH']
    quotes.pop('600005.SH')
    assert not pool_environment.describe(window, rows, (snapshot, quotes), prior)['peers']


def fixture(monkeypatch):
    monkeypatch.setattr(pool_risk, 'MIN_NAMES', 2)
    window, sample = signals()
    days = training(sample)
    context = pool_environment.describe(window, sample['rows'], tape()[:2], tape()[2])
    contexts = {(d['day'], SLOT): deepcopy(context) for d in days}
    contexts[DAY, SLOT] = context
    return window, sample, days, contexts


def test_arms_share_mature_sample_weights_and_fall_back_per_stock(monkeypatch):
    window, sample, days, contexts = fixture(monkeypatch)
    baseline = pool_risk.predict(window, sample, days)
    prior = deepcopy(days)
    current = contexts[DAY, SLOT]
    current['peers'].pop('600002.SH')
    current['peers']['600003.SH'].pop('flowScore')
    result = pool_adaptive.predict(window, sample, days, contexts)
    assert pool_adaptive.compatible(result, window, current)
    assert days == prior and {k: result[k] for k in baseline} == baseline
    scores = result['adaptive']['scores']
    assert scores['industry'][2] == scores['market'][2]
    assert scores['flow'][3] == scores['industry'][3]
    assert all(len(arm) == 2 and arm[-1] == '600001.SH' for arm in result['adaptive']['lists'].values())
    for change in ({'target': DAY}, {'known': 10**20}, {'slot': '14:45'}):
        assert pool_adaptive.predict(window, sample, days + [{**days[0], **change}], contexts) == result
    assert not pool_adaptive.compatible(result, window, {**current, 'breadth': .8})
    scores['market'][0]['up'] = 1.5
    assert not pool_adaptive.compatible(result, window, current)


def test_missing_context_or_history_does_not_change_the_base_estimate(monkeypatch):
    window, sample, days, contexts = fixture(monkeypatch)
    assert pool_adaptive.predict(window, sample, days, {})['adaptive']['status'] == 'NO_MARKET'
    for sector in contexts[days[0]['day'], SLOT]['peers'].values():
        sector.pop('flowScore')
    result = pool_adaptive.predict(window, sample, days, contexts)
    assert list(result['adaptive']['scores']) == ['market', 'industry']
    del contexts[days[0]['day'], SLOT]
    result = pool_adaptive.predict(window, sample, days, contexts)
    assert result['adaptive']['status'] == 'INSUFFICIENT' and result['status'] == 'READY'


def test_late_flow_is_only_visible_in_replay_and_never_added_to_forward_input(flow, monkeypatch):
    auto, now, *_ = flow
    window, _ = signals()
    now[0] = DECISION
    snapshot, quotes, prior = tape()
    monkeypatch.setattr(pool_environment.pool_signals, 'verified_market', lambda *_: (snapshot, quotes))
    archive = industry_flow.FlowArchive.model_validate([{'businessDate': '2026-09-18',
        'calculatedAt': prior['calculatedAt'], 'netInflow': prior['netInflow']}])
    industry_flow.sync(auto, archive)
    with auto.service.store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS overnight_context_snapshot(signal_date)')
        for origin, expected in (('FORWARD', None), ('REPLAY', '2026-09-18')):
            _, contexts = pool_environment.inputs(db, [{**window, 'origin': origin}], THROUGH)
            assert contexts[DAY, SLOT]['previous'] == expected


def test_forward_only_accepts_matching_challenger_and_never_refits(flow, monkeypatch):
    auto, now, *_ = flow
    window, sample, days, contexts = fixture(monkeypatch)
    result = pool_adaptive.predict(window, sample, days, contexts)
    auto.scanner.scan = lambda *_: scan()
    auto.tick()
    now[0] = AS_OF
    monkeypatch.setattr(pool_risk_job, 'forecast', lambda *_: result)
    original = auto.store.job(DAY + '|SCAN|' + SLOT)
    pool_risk_job.prepare(auto.store, ['test'], original, DECISION, auto.clock)
    monkeypatch.setattr(pool_adaptive, 'predict', lambda *_: pytest.fail('no retrain'))
    with auto.service.store.connect() as db:
        read = pool_risk_job.frozen
        assert read(db, window, sample, THROUGH, contexts[DAY, SLOT]) == result
        assert 'adaptive' not in read(db, window, sample, THROUGH, None)
        key = pool_risk_job.job_key(DAY, SLOT)
        record = auto.store.job(key)
        record['risk']['adaptive']['lists']['market'].reverse()
        record['checksum'] = pool_risk.digest(record['risk'])
        db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?', (json.dumps(record), key))
        assert 'adaptive' not in read(db, window, sample, THROUGH, contexts[DAY, SLOT])


def test_comparison_pairs_all_four_lists_and_keeps_missing_or_unfinished_days_visible(monkeypatch):
    from finscope_market_data.overnight import pool_risk_review
    from test_overnight_pool_risk_review import measured

    window, sample, days, contexts = fixture(monkeypatch)
    w = measured()
    w['risk'] = pool_adaptive.predict(window, sample, days, contexts)
    study = w['risk']['adaptive']
    a, b, c, d = sample['rows']
    w['risk']['lists']['balanced'] = [a, b]
    study['lists'] = {'market': [c, b], 'industry': [c, b], 'flow': [d, b]}
    other = deepcopy(w)
    other['risk']['adaptive']['context']['regime'] = 'BROAD_UP'
    other['risk']['adaptive']['context']['flowReceivedAt'] = '2026-12-13T00:01:12'
    other['rows'][3].pop('return')
    other['rows'][3]['missing'] = 'NO_TRADE'
    partial = deepcopy(w)
    partial['risk']['adaptive']['lists'].pop('flow')
    result = pool_risk_review.summary([w, other, partial])
    all_days, up, down = result['adaptive']['groups']
    assert result['adaptive']['incomplete'] == 1
    assert all_days['paired'] == 1 and all_days['windows'] == 2 and all_days['importedLater'] == 1
    assert all_days['evaluated'] == 2 and all_days['count'] == 7
    assert all_days['arms']['balanced']['down'] == 1
    assert all_days['arms']['flow']['up'] == all_days['arms']['flow']['avoidedDown'] == 1
    assert all_days['arms']['flow']['mean'] == pytest.approx(.05)
    assert all_days['arms']['flow']['withoutBest'] is None
    assert up['paired'] == 0 and 'mean' not in up['arms']['flow']
    assert down['paired'] == 1 and down['regime'] == 'BROAD_DOWN'
    shown = next(r for r in result['days'][1]['adaptive']['rows'] if r['code'] == d)
    assert shown['estimates']['flow']['rank'] == 1 and shown['missing'] == 'NO_TRADE'
    assert shown['return'] is None and 'balanced' not in shown['estimates']


def test_no_best_day_stat_drops_largest_paired_difference_instead_of_highest_gross_move(monkeypatch):
    from finscope_market_data.overnight import pool_risk_review
    from test_overnight_pool_risk_review import measured

    window, sample, days, contexts = fixture(monkeypatch)
    w = measured()
    w['risk'] = pool_adaptive.predict(window, sample, days, contexts)
    a, b, c, d = sample['rows']
    w['risk']['lists']['balanced'] = [a, b]
    w['risk']['adaptive']['lists']['flow'] = [c, b]
    second = deepcopy(w)
    second['rows'][0]['return'] = .12
    second['rows'][2]['return'] = .1
    arm = pool_risk_review.adaptive_group([w, second], 'ALL')['arms']['flow']
    assert arm['withoutBest'] == pytest.approx(-.01)
