from copy import deepcopy
from datetime import datetime, timedelta
import json

import pytest

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.overnight import pool_risk, pool_risk_job, pool_signals, pool_trial
from test_overnight_automation import flow
from test_overnight_pool_trial import DAY, SLOT, THROUGH, job, scan

DECISION = datetime.fromisoformat(DAY + 'T' + SLOT)
AS_OF = DECISION - pool_signals.LEAD


def signals():
    window = pool_trial.read_window(job(), DAY, SLOT, THROUGH)
    rows = {code: pool_signals.reading(r, {}, None) for code, r in window['rows'].items() if r['broadEligible']}
    return window, {'asOf': AS_OF.isoformat(), 'rows': rows, 'marketAt': None}


def training(sample):
    rows = [(k, pool_signals.features(r), (-1, 0, 1, 0)[i]) for i, (k, r) in enumerate(sample['rows'].items())]
    return [{'day': f'2026-08-{i + 1:02}', 'slot': SLOT, 'target': f'2026-08-{i + 2:02}',
             'known': 1, 'rows': rows} for i in range(pool_risk.MIN_DAYS)]


def test_fade_uses_latest_return_and_known_high_and_stall_requires_coverage():
    row = {**scan()['observations'][1], 'changePct': 8.}
    bare = pool_signals.reading(row, {}, None)
    assert bare['overheated'] and bare['fade'] is None and bare['stall'] is None
    earlier = {'observedAt': DAY + 'T14:19', 'return': .12, 'drawdown': 0.}
    observed = pool_signals.reading(row, earlier, (1.6, -.005))
    assert observed['drawdown'] == pytest.approx(1 - 1.08 / 1.12)
    assert observed['fade'] and observed['stall']
    assert not pool_signals.reading({**row, 'instrumentCode': '300001.SZ'}, {}, None)['overheated']
    assert pool_signals.reading({**row, 'volumeRatio': 2., 'changePct': 1.}, {}, None)['stall']
    assert not pool_signals.reading(row, {**earlier, 'observedAt': DAY + 'T14:21'}, None)['fade']


def test_volume_increments_require_the_same_source_and_enough_overlapping_quotes():
    count = pool_signals.MIN_OVERLAP
    first = {'day': DAY, 'cutoff': SLOT, 'source': 'A', 'finishedAt': DAY + 'T14:21',
             'rows': {i: {'amount': 90, 'quoteAt': DAY + 'T14:20', 'changePct': 1} for i in range(count)}}
    last = {**first, 'cutoff': '14:45',
            'rows': {i: {'amount': 100, 'quoteAt': DAY + 'T14:40', 'changePct': 1} for i in range(count)}}
    last['rows'][0]['amount'] = 120
    assert pool_signals.turnover(first, last)[0] == pytest.approx((2.5, 0.))
    assert not pool_signals.turnover(first, {**last, 'source': 'B'})
    last['rows'][0]['amount'] = 89
    assert not pool_signals.turnover(first, last)


def test_mature_data_only_and_missing_training_fail_closed():
    window, sample = signals()
    days = training(sample)
    expected = pool_risk.predict(window, sample, days)
    assert expected['status'] == 'READY' and pool_risk.compatible(expected, window, sample)
    assert all(0 <= r['down'] + r['up'] <= 1 for r in expected['rows'])
    assert pool_risk.predict(window, sample, days[:-1])['status'] == 'INSUFFICIENT'
    late = int(local(AS_OF).timestamp()) * 1_000_000_000
    for change in ({'slot': '14:45'}, {'known': late}, {'target': DAY}):
        assert pool_risk.predict(window, sample, days + [{**days[0], **change}]) == expected
    assert not pool_risk.compatible({**expected, 'latestRevision': late}, window, sample)
    changed = deepcopy(sample)
    changed['rows']['600000.SH']['volumeRatio'] = 7.
    assert not pool_risk.compatible(expected, window, changed)


def test_balancing_removes_the_high_risk_name_without_taking_an_exploration_slot():
    window, _ = signals()
    rows = [{'code': '600000.SH', 'up': .51, 'down': .45}, {'code': '600001.SH', 'up': .8, 'down': .1},
            {'code': '600002.SH', 'up': .4, 'down': .1}]
    plan = pool_risk.plan(window, rows)
    assert plan['base'] == plan['upOnly'] == ['600000.SH', '600001.SH']
    assert plan['balanced'] == ['600002.SH', '600001.SH']


def test_only_on_time_frozen_jobs_are_reused_and_only_once(flow, monkeypatch):
    auto, now, _, _ = flow
    auto.service.daily_inputs = type('Daily', (), {'directories': ['test']})()
    auto.scanner.scan = lambda *_: scan()
    auto.tick()
    now[0] = AS_OF
    window, sample = signals()
    result = pool_risk.predict(window, sample, training(sample))
    calls = []

    def forecast(*args):
        calls.append(True)
        return result

    monkeypatch.setattr(pool_risk_job, 'forecast', forecast)
    auto.tick()
    auto.tick()
    assert len(calls) == 1
    key = pool_risk_job.job_key(DAY, SLOT)
    saved = auto.store.job(key)
    with auto.service.store.connect() as db:
        assert pool_risk_job.frozen(db, window, sample, THROUGH) == result
        for change in ({'finishedAt': DECISION.isoformat()}, {'checksum': 'edited'}, {'status': 'MISSED'}):
            db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?', (json.dumps({**saved, **change}), key))
            assert pool_risk_job.frozen(db, window, sample, THROUGH) is None
    assert all(j['key'] != key for j in auto.store.jobs())


def test_failed_risk_evaluation_does_not_modify_or_block_the_main_scan(flow, monkeypatch):
    auto, now, _, _ = flow
    auto.service.daily_inputs = type('Daily', (), {'directories': ['test']})()
    auto.scanner.scan = lambda *_: scan()
    auto.tick()
    original = auto.store.job(DAY + '|SCAN|' + SLOT)
    now[0] = AS_OF

    def fail(*args):
        raise ValueError('bad input')

    monkeypatch.setattr(pool_risk_job, 'forecast', fail)
    auto.tick()
    assert auto.store.job(pool_risk_job.job_key(DAY, SLOT))['status'] == 'FAILED'
    assert auto.store.job(DAY + '|SCAN|' + SLOT) == original


def test_live_view_needs_a_finished_matching_job_and_never_joins_realized_prices(flow, monkeypatch):
    from finscope_market_data.overnight import pool_risk_review

    auto, now, _, _ = flow
    auto.scanner.scan = lambda *_: scan()
    auto.tick()
    now[0] = AS_OF + timedelta(seconds=12)
    window, sample = signals()
    result = pool_risk.predict(window, sample, training(sample))
    monkeypatch.setattr(pool_risk_job, 'forecast', lambda *_: result)
    original = auto.store.job(DAY + '|SCAN|' + SLOT)
    assert pool_risk_review.today(auto.store, original, now[0]) is None
    pool_risk_job.prepare(auto.store, ['test'], original, DECISION, auto.clock)
    assert pool_risk_review.today(auto.store, original, AS_OF) is None
    visible = pool_risk_review.today(auto.store, original, now[0])
    assert visible['target'] == '2026-09-22' and visible['day'] == DAY
    assert all(row['return'] is None and row['missing'] == 'PENDING' for row in visible['rows'])
    assert pool_risk_review.today(auto.store, original, THROUGH) is None
    original['observations'][0]['amount'] += 1
    assert pool_risk_review.today(auto.store, original, now[0]) is None
