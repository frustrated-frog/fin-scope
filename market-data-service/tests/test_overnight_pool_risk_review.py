from copy import deepcopy
from datetime import date
import json
import sqlite3

import pytest

from finscope_market_data.overnight import pool_risk, pool_risk_review, pool_signals
from test_overnight_pool_risk import signals, training, THROUGH


def measured():
    scan, sample = signals()
    risk = pool_risk.predict(scan, sample, training(sample))
    rows = [{'code': code, 'name': code, 'signals': r, 'qualified': True, 'return': change}
            for (code, r), change in zip(sample['rows'].items(), (-.03, 0., .03, .1), strict=True)]
    a, b, c, d = sample['rows']
    risk['lists'] = {'base': [a, b], 'upOnly': [d, b], 'balanced': [c, b]}
    return {**scan, 'target': '2026-09-22', 'rows': rows, 'risk': risk}


def test_risk_tradeoffs_count_replaced_names_and_require_prices_for_every_list():
    w = measured()
    arms = pool_risk_review.comparison([w])
    assert arms['paired'] == 1
    assert arms['base']['down'] == arms['balanced']['avoidedDown'] == arms['balanced']['addedUp'] == 1
    assert arms['balanced']['down'] == arms['balanced']['lostUp'] == arms['balanced']['addedDown'] == 0
    assert arms['balanced']['mean'] == pytest.approx(.015)
    assert arms['withoutBest'] is None
    w['rows'][-1].pop('return')
    summary = pool_risk_review.summary([w])
    assert summary['comparison'] == {'windows': 1, 'paired': 0}
    assert summary['errors']['count'] == 3
    assert any(r['upOnly'] == 1 and r['return'] is None for r in summary['days'][0]['rows'] if 'upOnly' in r)


def test_brier_and_intraday_flag_comparisons_weight_days_not_names_and_ignore_missing_signals():
    first, second = measured(), measured()
    for w, y in ((first, .03), (second, -.03)):
        for r in w['rows']:
            r['return'] = y
            r['signals']['stall'] = None
        for r in w['risk']['rows']:
            r.update(up=.25, down=.5)
        w['risk']['priors'] = {'up': .5, 'down': .5}
    second['rows'] = second['rows'][:2]
    first['rows'][0]['signals']['stall'] = True
    first['rows'][1]['signals']['stall'] = False
    stats = pool_risk_review.errors([first, second])
    assert stats['up'] == pytest.approx((.75**2 + .25**2) / 2)
    assert stats['upPrior'] == stats['down'] == .25
    flags = pool_risk_review.signal_rates([first, second], 'stall')
    assert flags['days'] == 1 and flags['positive'] == 1 and flags['unknown'] == 4
    assert flags['other']['up'] == flags['hit']['up'] == 1


def test_forward_missing_job_is_never_recomputed_or_classed_as_replay(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key TEXT PRIMARY KEY, payload TEXT)')
    scan, _ = signals()
    scan['origin'] = 'FORWARD'
    w = measured()
    monkeypatch.setattr(pool_risk, 'predict', lambda *_: pytest.fail('no replay for missing forward data'))
    pool_risk_review.attach(db, [scan], [w], {}, THROUGH)
    summary = pool_risk_review.summary([w])
    assert summary['status'] == {'NOT_FROZEN': 1}
    assert summary['errors'] is None and not summary['days']
    db.close()


def test_both_daily_package_revisions_and_target_date_control_training():
    w, sample = signals()
    w['target'] = str(date(2026, 9, 22))
    w['rows'] = [{'code': str(i), 'return': .03} for i in range(18)]
    reading = next(iter(sample['rows'].values()))
    sample['rows'] = {row['code']: reading for row in w['rows']}
    inputs = {(w['day'], w['cutoff']): sample}
    first = {'status': 'AVAILABLE', 'sha256': 'a', 'revision': 99}
    files = {w['day']: first, w['target']: {**first, 'revision': 80}}
    days = pool_risk.training_days([w], inputs, files)
    assert days[0]['known'] == 99 and days[0]['rows'][0][-1] == 1
    files[w['target']]['revision'] = 101
    assert pool_risk.training_days([w], inputs, files)[0]['known'] == 101
    files.pop(w['day'])
    assert not pool_risk.training_days([w], inputs, files)


def test_market_tape_received_after_input_deadline_is_not_retrofitted():
    scan, _ = signals()
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_context_snapshot(signal_date, cutoff, received_at, payload)')
    day, slot = scan['day'], scan['cutoff']
    db.execute('INSERT INTO overnight_context_snapshot VALUES(?,?,?,?)',
               (day, slot, day + 'T14:27:01', json.dumps({'receivedAt': day + 'T14:27:01'})))
    sample = pool_signals.inputs(db, [scan])[day, slot]
    assert not sample['marketAt'] and all(r['fade'] is None for r in sample['rows'].values())
    late = deepcopy(scan)
    late['finishedAt'] = day + 'T14:27:01'
    assert not pool_signals.inputs(db, [late])
    db.close()
