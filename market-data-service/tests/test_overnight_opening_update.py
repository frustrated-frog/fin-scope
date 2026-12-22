from collections import Counter
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_update as model, opening_review as review, opening_window as window
from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.provider import MinuteBatch
from test_overnight_automation import flow

DAY = '2026-12-21'
START, END = window.bounds(DAY)
CODES = [f'60000{i}.SH' for i in range(6)]


def price(day, stamp, close=11.):
    return MinuteBar(ended_at=f'{day}T{stamp}', open=10.9, high=max(11.1, close),
                     low=min(10.8, close), close=close, amount=1.e7)


def save_cohort(db, day, cutoff, with_labels):
    previous = previous_session(day)
    at = datetime.fromisoformat(f'{previous}T{cutoff}')
    job = {'key': f'{previous}|TAIL|{cutoff}', 'phase': 'PREDICT', 'mode': 'TAIL_ENTRY', 'status': 'COMPLETED',
           'signalDate': str(previous), 'cutoff': cutoff, 'startedAt': at.isoformat(), 'candidates': [], 'results': [],
           'finishedAt': (at + timedelta(seconds=45)).isoformat(), 'snapshotAt': (at - timedelta(minutes=4)).isoformat()}
    for i, code in enumerate(CODES):
        report_id = f'{previous}-{cutoff}-{code}'
        report = {'id': report_id, 'generatedAt': at.isoformat(), 'mode': job['mode'], 'instrumentCode': code,
                  'signalDate': str(previous), 'cutoff': cutoff, 'targetDate': str(day), 'costBps': 20.,
                  'evidenceKind': 'FORWARD', 'jointResearch': {'cohort': 'AUTOMATIC'},
                  'closeDirection': {'target': TARGET, 'upProbability': .6},
                  'targets': [{'target': '10:00', 'joint': {'status': 'AVAILABLE', 'expectedNetReturn': i / 100}}]}
        db.execute('INSERT INTO overnight_prediction VALUES(?,?,?,?,?)',
                   (report_id, report_id, at.isoformat(), json.dumps(report), '[]'))
        job['results'].append({'instrumentCode': code, 'reportId': report_id, 'evidenceKind': 'FORWARD'})
        job['candidates'].append({'instrumentCode': code, 'instrumentName': code})
        if with_labels:
            outcome(db, report_id, f'{day}T10:03:00', .01 if i % 2 else -.01)
    db.execute('INSERT INTO overnight_automation_job VALUES(?,?)', (job['key'], json.dumps(job)))


def outcome(db, report_id, stamp, net):
    item = {'target': '10:00', 'actualNetReturn': net, 'proxyEntryPrice': 10.}
    db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)', (report_id, stamp, json.dumps({'targets': [item]})))


@pytest.fixture
def opening(flow):
    auto, now, _, _ = flow
    now[0] = START
    ActionVerificationStore(auto.service.store)
    day = START.date()
    with auto.service.store.connect() as db:
        save_cohort(db, day, '14:30', False)
        save_cohort(db, day, '14:45', False)
        for n in range(85):
            day = previous_session(day)
            if n < model.CALIBRATION_DAYS:
                save_cohort(db, day, '14:30', True)
            for i, code in enumerate(CODES):
                move = (i - 2.5) / 100
                for bar in (price(day, model.START, 11 + move), price(day, model.TARGET, 11 + 4 * move)):
                    db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                               (code, bar.ended_at.isoformat(), bar.model_dump_json()))
    calls = Counter()

    def fetch(code, at):
        calls[code] += 1
        return MinuteBatch([price(DAY, model.START)], 'SINA_5M_RAW', [])

    auto.service.provider = SimpleNamespace(fetch=fetch)
    return auto, now, calls


def test_real_cohort_once_per_stock_restart_and_first_exit_net_bridge(opening):
    auto, now, calls = opening
    now[0] -= timedelta(seconds=1)
    auto.tick()
    assert not calls
    now[0] = START
    auto.tick()
    restarted = OvernightAutomation(auto.service, auto.scanner)
    now[0] += timedelta(seconds=10)
    restarted.tick()
    assert calls == Counter(CODES)
    plan = auto.store.get(window.plan_key(DAY))
    assert plan['model']['through'] < DAY and plan['model']['trainingThrough'] < plan['model']['calibrationStart']
    assert plan['model']['samples'] == 85 * 6
    with auto.service.store.connect() as db:
        first = review.report(db, now[0], count=1)
        assert len(first['groups']) == 2
        assert all(g['quotes'] == 6 and g['samples'] == 0 for g in first['groups'])
        for g in first['groups']:
            r = g['windows'][0]['rows'][0]
            assert r['code'] == CODES[-1] and r['status'] == 'PENDING' and 'actualMove' not in r
            outcome(db, r['reportId'], DAY + 'T09:59:59', .8)
            outcome(db, r['reportId'], DAY + 'T10:01:00', .12)
            outcome(db, r['reportId'], DAY + 'T10:02:00', -.12)
        # Revised cached prices may never replace a received opening quote.
        db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                   (CODES[-1], DAY + 'T09:35:00', price(DAY, '09:35', 15.).model_dump_json()))
        end = START.replace(hour=11)
        result = review.report(db, end, count=1)
        for group in result['groups']:
            r = group['windows'][0]['rows'][0]
            assert group['samples'] == group['unchecked'] == 1
            assert r['actualMove'] == pytest.approx(.02) and r['actualNet'] == .12
            assert r['close'] == 11. and r['p10'] <= r['p90']
            assert r['updatedNet'] == pytest.approx(1.1 * (1 + r['expectedMove']) - 1.002)
        db.execute("UPDATE overnight_prediction SET payload=json_set(payload,'$.costBps',50) WHERE id=?",
                   (r['reportId'],))
        assert review.report(db, end, count=1)['skipped'][0]['reason'] == 'UNVERIFIED'


def test_stale_unusable_duplicate_and_failed_quotes_retry_without_lookahead(opening):
    auto, now, _ = opening
    calls = Counter()

    def fetch(code, at):
        calls[code] += 1
        if code == CODES[0]:
            raise TimeoutError
        bar = price(DAY, '09:35')
        rows = {CODES[1]: [price(DAY, '09:40')], CODES[2]: [bar, bar],
                CODES[3]: [bar.model_copy(update={'amount': 0})], CODES[4]: [price('2026-12-18', '09:35')]}
        return MinuteBatch(rows.get(code, [bar]), 'SINA_5M_RAW', [])

    auto.service.provider.fetch = fetch
    for _ in range(5):
        auto.tick()
    assert calls == Counter({code: 3 for code in CODES[:-1]} | {CODES[-1]: 1})
    record = auto.store.get(window.quote_key(DAY, CODES[-1]))
    plan = auto.store.get(window.plan_key(DAY))
    assert window.verified_quote(plan, CODES[-1], record, END)
    for changes in ({'probability': 5.}, {'frozenAt': END.isoformat()}, {'planId': 'wrong'}, {'code': 'other'}):
        updated = {**record, **changes}
        updated.pop('fingerprint')
        assert not window.verified_quote(plan, CODES[-1], window.seal(updated), END)
    with auto.service.store.connect() as db:
        assert review.report(db, END, count=1)['groups'][0]['quotes'] == 1


def test_deadline_rechecked_inside_write_lock_and_on_delayed_source(opening):
    auto, now, calls = opening
    times = iter([END - timedelta(microseconds=1), END])
    assert auto.store.freeze_window('late', lambda: next(times), START, END, lambda at: {'v': 1}) is None
    assert not auto.store.get('late')

    def fetch(code, at):
        now[0] = END
        calls[code] += 1
        return MinuteBatch([price(DAY, '09:35')], 'EASTMONEY_5M_RAW', [])

    auto.service.provider.fetch = fetch
    auto.tick()
    auto.tick()
    assert calls and not any(auto.store.get(window.quote_key(DAY, code)) for code in CODES)


def test_missing_tail_has_no_quote_request_or_replay_substitution(flow):
    auto, now, _, _ = flow
    now[0] = START
    auto.tick()
    with auto.service.store.connect() as db:
        result = review.report(db, END, count=1)
    assert result['origin'] == 'FORWARD' and not result['groups']
    assert result['skipped'] == [{'day': DAY, 'reason': 'NO_TAIL'}]


def test_opening_training_rejects_duplicate_and_ignores_today_and_future(opening):
    auto, _, _ = opening
    with auto.service.store.connect() as db:
        samples = list(model.history(db, CODES, DAY))
        assert model.fit(samples, '2026-09-01') is None
        fit = model.fit(samples, DAY)
        assert fit and fit == model.fit(samples + [(DAY, CODES[0], [1.e5] * 9, .99)], DAY)
        with pytest.raises(ValueError, match='Duplicate'):
            model.fit(samples + [samples[-1]], DAY)
        before = window.prepare(db, DAY)
        db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                   (CODES[0], DAY + 'T10:00:00', price(DAY, '10:00', 20.).model_dump_json()))
        assert before == window.prepare(db, DAY)


def test_daily_weighting_and_missing_prices_in_summary():
    def stats(actual):
        return review.metrics([{'status': 'SETTLED', 'probability': .5, 'expectedMove': 0.,
            'actualMove': y, 'p10': -.01, 'p90': .01, 'expected': 0., 'actualNet': y, 'updatedNet': 0.,
            'verified': True} for y in actual] + [{'status': 'NO_QUOTE'}])
    result = review.summarize([stats([0., 0.]), stats([.03])])
    assert result['samples'] == 3 and result['correct'] == 2 and result['candidates'] == 5
    assert result['mae'] == .015 and result['coverage'] == .5
