from collections import Counter
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_accuracy, opening_activity, opening_direction, opening_extremes
from finscope_market_data.overnight import opening_flat, opening_gap, opening_persistence, opening_update as model
from finscope_market_data.overnight import opening_activity_shift, opening_ceiling, opening_flat_history, opening_marks
from finscope_market_data.overnight import opening_liquidity
from finscope_market_data.overnight import opening_resolution, opening_shape
from finscope_market_data.overnight import opening_review as review, opening_window as window
from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.capture import OvernightCapture
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.provider import MinuteBatch
from finscope_market_data.overnight.service import OvernightService
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
from test_overnight_automation import flow

DAY = '2026-12-21'
PLAN_START, END = window.bounds(DAY)
START = window.quote_start(DAY)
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
        report['request'] = {k: report[k] for k in ('instrumentCode', 'signalDate', 'mode', 'cutoff', 'costBps')}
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


def test_freeze_plan_early_but_delay_request_even_after_restart(opening):
    auto, now, calls = opening
    now[0] = PLAN_START
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    assert plan['frozenAt'] == DAY + 'T09:35:03'
    assert plan['quoteNotBefore'] == DAY + 'T09:35:20'
    assert not calls and not auto.opening.attempts
    restarted = OvernightAutomation(auto.service, auto.scanner)
    now[0] = START - timedelta(microseconds=1)
    restarted.tick()
    assert not calls and not restarted.opening.attempts
    now[0] = START
    restarted.tick()
    assert calls == Counter(CODES)
    quote = auto.store.get(window.quote_key(DAY, CODES[0]))
    assert quote['requestedAt'] == START.isoformat()
    assert window.valid_plan(plan, DAY, END) and window.verified_quote(plan, CODES[0], quote, END)
    edited = {k: v for k, v in quote.items() if k != 'fingerprint'}
    for value in (PLAN_START.isoformat(), (START + timedelta(seconds=1)).isoformat(), None, 'invalid'):
        changed = window.seal({**edited, 'requestedAt': value})
        assert not window.verified_quote(plan, CODES[0], changed, END)
    del edited['requestedAt']
    assert not window.verified_quote(plan, CODES[0], window.seal(edited), END)
    earlier = {k: v for k, v in plan.items() if k not in ('fingerprint', 'quoteNotBefore', 'priceMarkVersion')}
    assert not window.valid_plan(window.seal({**earlier, 'quoteNotBefore': PLAN_START.isoformat()}), DAY, END)
    legacy = window.seal(earlier)
    original = window.seal({**edited, 'planId': legacy['fingerprint'],
                            'receivedAt': PLAN_START.isoformat(), 'frozenAt': PLAN_START.isoformat()})
    assert window.valid_plan(legacy, DAY, END) and window.verified_quote(legacy, CODES[0], original, END)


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


@pytest.fixture
def mixed_opening(opening):
    auto, _, _ = opening
    with auto.service.store.connect() as db:
        db.execute("UPDATE overnight_outcome SET payload=json_set(payload,'$.targets[0].actualNetReturn',0.2)"
                   " WHERE prediction_id LIKE ?", ('%' + CODES[0],))
    return opening


def test_ten_oclock_refresh_prioritizes_sealed_quotes_once_across_lists_and_restarts(mixed_opening):
    auto, now, calls = mixed_opening
    auto.tick()
    calls.clear()
    previous = previous_session(START.date())

    def fetch(code, at):
        calls[code] += 1
        bars = [price(previous, '14:40'), price(previous, '14:55'), price(DAY, '10:00', 11.22)]
        return MinuteBatch(bars, 'SINA_5M_RAW', [])

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), lambda: now[0])
    capture = OvernightCapture(service, auto.opening)
    now[0] = START.replace(hour=10, minute=0, second=19)
    capture.last_settlement = now[0]
    capture.tick()
    assert not calls
    now[0] += timedelta(seconds=1)
    capture.tick()
    assert len(calls) == sum(calls.values()) == 3
    now[0] += timedelta(seconds=20)
    restarted = OvernightCapture(service, OvernightAutomation(service, auto.scanner).opening)
    restarted.tick()
    assert calls == Counter(CODES)
    now[0] += timedelta(seconds=20)
    assert not restarted.opening.pending_exits(now[0])
    with service.store.connect() as db:
        scores = review.report(db, now[0], count=1)
        prices = scores['priceDirection']
        assert prices['quotes'] == prices['samples'] == 6
        assert prices['withoutTradeLabel'] == prices['onePrice'] == 0
        assert prices['scores']['probability']['up'] == 6 and not prices['verifiedScores']
        paired = scores['moveBlendByStock'][0]
        assert paired['duplicates'] == paired['comparison']['samples'] == 6
        assert paired['comparison']['previousField'] == 'baseProbability'
        for group in scores['groups']:
            assert group['accuracy']['moveBlendComparison']['samples'] == 6
            assert group['samples'] == 6
            assert all(r['actualMove'] == pytest.approx(.02) for r in group['windows'][0]['rows'])


def test_first_positive_amount_price_is_separate_from_trade_labels_and_frozen_once(opening):
    auto, now, _ = opening
    auto.tick()
    start, end = opening_marks.bounds(DAY)
    now[0] = start
    bar = MinuteBar(ended_at=DAY + 'T10:00', open=11., high=11., low=11., close=11., amount=1.e6)

    def batch(*bars):
        return MinuteBatch(bars, 'SINA_5M_RAW', [])

    revised = price(DAY, '10:00', 11.5)
    auto.opening.freeze_marks(start, {
        CODES[0]: batch(bar), CODES[1]: batch(revised), CODES[2]: batch(bar, revised),
        CODES[3]: batch(bar.model_copy(update={'amount': 0})), CODES[4]: batch(price(DAY, '10:05')),
        CODES[5]: MinuteBatch([bar], 'CACHE', [])})
    first = auto.store.get(opening_marks.key(DAY, CODES[0]))
    assert first and first['bar']['close'] == 11.
    with auto.service.store.connect() as db:
        assert review.report(db, start, count=1)['priceDirection'] is None
    now[0] += timedelta(seconds=2)
    restarted = OvernightAutomation(auto.service, auto.scanner).opening
    restarted.freeze_marks(now[0], {CODES[0]: batch(revised)})
    assert auto.store.get(opening_marks.key(DAY, CODES[0])) == first
    archive = []
    with auto.service.store.connect() as db:
        result = review.report(db, now[0], count=1, archive=archive)
        assert all(g['samples'] == 0 for g in result['groups'])
        prices = result['priceDirection']
        assert prices['quotes'] == 6 and prices['samples'] == prices['withoutTradeLabel'] == 2
        assert prices['onePrice'] == 1 and prices['missing'] == 4
        assert prices['scores']['probability']['up'] == 1
        for group in result['groups']:
            check = group['windows'][0]['priceCheck']
            assert check['samples'] == check['withoutTradeLabel'] == 2
            assert check['missing'] == 4 and check['directionChanges'] == 0
            assert check['scores']['probability'] == prices['scores']['probability']
            first_mark = next(r for r in check['rows'] if r['code'] == CODES[0])
            assert first_mark['end'] == 11. and 'probability' not in first_mark
        assert archive[0]['priceMarks'] == {code: auto.store.get(opening_marks.key(DAY, code)) for code in CODES[:2]}
        replay = review.report(db, now[0], count=1, replay=True)
        assert replay['priceDirection'] is None
        assert all('priceCheck' not in g['windows'][0] for g in replay['groups'])
    now[0] = end
    restarted.freeze_marks(start, {CODES[2]: batch(revised)})
    assert not auto.store.get(opening_marks.key(DAY, CODES[2]))
    check = end + timedelta(days=1)
    for code in CODES[:2]:
        ActionVerificationStore(auto.service.store).save({
            'status': 'COVERED', 'instrumentCode': code, 'source': BaostockActionProvider.source,
            'fromDate': DAY, 'throughDate': DAY, 'exDates': [DAY] if code == CODES[1] else []}, check)
    with auto.service.store.connect() as db:
        prices = review.report(db, check + timedelta(seconds=1), count=2)['priceDirection']
        assert prices['exDates'] == prices['samples'] == prices['verified'] == 1
        assert prices['verifiedScores']['probability']['up'] == 0
    auto.store.put(opening_marks.key(DAY, CODES[0]), {**first, 'source': 'EASTMONEY_5M_RAW'})
    with auto.service.store.connect() as db:
        prices = review.report(db, now[0], count=1)['priceDirection']
        assert prices['invalid'] == prices['samples'] == 1


def test_shared_prices_never_borrow_the_other_lists_settlement_or_coverage():
    row = {'code': 'A', 'probability': .53, 'status': 'SETTLED', 'actualMove': -.01}
    records = {c: {'day': DAY, 'code': c, 'status': 'PRICED', 'verified': True, 'up': True,
                   'onePrice': False, 'probability': .53, 'tradeLabel': True} for c in ('A', 'B')}
    check = opening_marks.list_check([row], records, ('probability',))
    assert check['samples'] == check['directionChanges'] == 1 and check['withoutTradeLabel'] == 0
    assert check['verifiedScores']['probability']['correct'] == 1 and check['rows'][0]['directionChanged']
    missing = opening_marks.list_check([{**row, 'status': 'MISSING_EXIT'}], records, ('probability',))
    assert missing['withoutTradeLabel'] == 1 and missing['directionChanges'] == 0
    assert records['A']['tradeLabel'] and 'directionChanged' not in records['A']
    assert opening_marks.list_check([{'code': 'B', 'status': 'NO_QUOTE'}], records, ('probability',)) is None


@pytest.mark.parametrize('manual', [False, True])
def test_first_fresh_exit_during_priority_cooldown_is_not_lost_to_a_later_revision(opening, manual, monkeypatch):
    auto, now, _ = opening
    auto.tick()
    now[0] = opening_marks.bounds(DAY)[0]
    previous = previous_session(START.date())
    calls = Counter()

    def fetch(code, at):
        calls[code] += 1
        bars = [price(previous, '14:40'), price(previous, '14:55')]
        if calls[code] > 1:
            bars.append(price(DAY, '10:00', 11.2 if calls[code] == 2 else 10.8))
        return MinuteBatch(bars, 'SINA_5M_RAW', [])

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), lambda: now[0])
    capture = OvernightCapture(service, auto.opening)
    for _ in range(2):
        capture.tick()
        now[0] += timedelta(seconds=20)
    assert calls == Counter(CODES) and not auto.opening.pending_exits(now[0])
    if manual:
        from fastapi.testclient import TestClient
        from finscope_market_data.app import create_app

        monkeypatch.setattr('finscope_market_data.app.OvernightCapture', lambda *args: capture)
        client = TestClient(create_app())
        response = client.post('/v1/quant/overnight/settle')
        assert response.status_code == 200 and response.json() == service.store.history()
    else:
        capture.tick()
    refreshed = {c for c in CODES if calls[c] == 2}
    assert len(refreshed) == 3 and sum(calls.values()) == 9
    assert all(auto.store.get(opening_marks.key(DAY, c)) for c in refreshed)
    restarted = OvernightCapture(service, OvernightAutomation(service, auto.scanner).opening)
    now[0] += timedelta(minutes=2)
    restarted.tick()
    assert all(calls[c] == 2 for c in CODES)
    now[0] += timedelta(seconds=20)
    assert not restarted.opening.pending_exits(now[0])
    restarted.refresh_outcomes()
    now[0] += timedelta(seconds=1)
    assert sum(calls.values()) == 15
    with service.store.connect() as db:
        result = review.report(db, now[0], count=1)
        check = result['priceDirection']
        assert check['samples'] == 6 and all(r['end'] == 11.2 for r in check['rows'])
        assert all(g['windows'][0]['priceCheck']['directionChanges'] == 0 for g in result['groups'])


def test_price_recording_failure_does_not_prevent_trade_settlement(opening, monkeypatch, caplog):
    auto, now, _ = opening
    auto.tick()
    now[0] = opening_marks.bounds(DAY)[0]
    previous = previous_session(START.date())

    def fetch(code, at):
        bars = [price(previous, '14:40'), price(previous, '14:55'), price(DAY, '10:00', 11.2)]
        return MinuteBatch(bars, 'SINA_5M_RAW', [])

    def fail(requested, fresh):
        raise OSError('simulated mark write error')

    monkeypatch.setattr(auto.opening, 'freeze_marks', fail)
    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), lambda: now[0])
    OvernightCapture(service, auto.opening).tick()
    assert 'Failed to record fresh opening prices' in caplog.text
    with service.store.connect() as db:
        result = review.report(db, now[0] + timedelta(seconds=1), count=1)
        assert result['priceDirection']['missing'] == 6
        assert all(g['samples'] == 3 for g in result['groups'])


def test_cached_settlement_does_not_satisfy_a_missing_fresh_price(opening):
    auto, now, _ = opening
    auto.tick()
    now[0] = opening_marks.bounds(DAY)[0]
    previous = previous_session(START.date())
    for code in CODES:
        auto.service.store.save_bars(code, [price(previous, '14:40'), price(previous, '14:55'), price(DAY, '10:00')])

    def timeout(code, at):
        raise TimeoutError

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=timeout), lambda: now[0])
    capture = OvernightCapture(service, auto.opening)
    capture.tick()
    now[0] += timedelta(seconds=1)
    with service.store.connect() as db:
        result = review.report(db, now[0], count=1)
        assert all(g['samples'] == 3 for g in result['groups'])
        assert result['priceDirection']['missing'] == 6
    assert len(auto.opening.pending_exits(now[0])) == 6
    now[0] += timedelta(minutes=2)
    assert len(auto.opening.pending_exits(now[0])) == 12


def test_ten_oclock_refresh_excludes_invalid_quotes_and_bounds_failure_retries(opening):
    auto, now, calls = opening
    auto.tick()
    calls.clear()
    for code in CODES[1:]:
        auto.store.put(window.quote_key(DAY, code), None)
    auto.store.put(window.quote_key(DAY, CODES[-1]), {'source': 'INVALID'})

    def unavailable(code, at):
        calls[code] += 1
        raise TimeoutError()

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=unavailable), lambda: now[0])
    now[0] = START.replace(hour=10, minute=0)
    for _ in range(3):
        restarted = OvernightAutomation(service, auto.scanner).opening
        due = restarted.pending_exits(now[0])
        assert len(due) == 2
        service.refresh_reports(due, now[0])
        now[0] += timedelta(seconds=119)
        assert not restarted.pending_exits(now[0])
        now[0] += timedelta(seconds=1)
    assert calls == Counter({CODES[0]: 3})
    assert not OvernightAutomation(service, auto.scanner).opening.pending_exits(now[0])
    assert not restarted.pending_exits(now[0].replace(hour=11, minute=30))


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


def test_direction_uses_only_prior_cohorts_once_and_needs_both_classes(opening):
    auto, _, _ = opening
    with auto.service.store.connect() as db:
        samples = window.calibration(db, DAY)
        assert opening_direction.fit(samples[:-1], DAY) is None
        assert opening_direction.fit(samples, DAY) is None  # All fixture exits are below 11.
        mixed = [(d, c, x, .03 if c == CODES[0] else y) for d, c, x, y in samples]
        fitted = opening_direction.fit(mixed, DAY)
        assert fitted['samples'] == model.CALIBRATION_DAYS * len(CODES)
        assert fitted['through'] < DAY and fitted['days'] == 20
        assert fitted == opening_direction.fit(mixed[::-1] + [(DAY, CODES[0], [1.e5] * 9, 1.)], DAY)
        with pytest.raises(ValueError, match='Duplicate'):
            opening_direction.fit(mixed + [mixed[-1]], DAY)


def test_calibration_uses_second_exit_when_first_is_missing_and_deduplicates(opening):
    auto, _, _ = opening
    trade = previous_session(START.date())
    with auto.service.store.connect() as db:
        save_cohort(db, trade, '14:45', True)
        db.execute('DELETE FROM overnight_outcome WHERE prediction_id=?',
                   (f'{previous_session(trade)}-14:30-{CODES[0]}',))
        rows = window.calibration(db, DAY)
        assert len(rows) == len({r[:2] for r in rows}) == model.CALIBRATION_DAYS * len(CODES)
        assert any(r[:2] == (str(trade), CODES[0]) for r in rows)


def test_calibration_drops_disputed_raw_exit_before_counting_daily_peers(opening):
    auto, _, _ = opening
    trade = previous_session(START.date())
    with auto.service.store.connect() as db:
        save_cohort(db, trade, '14:45', True)
        db.execute("UPDATE overnight_outcome SET payload=json_set(payload,'$.targets[0].actualNetReturn',0.2)"
                   " WHERE prediction_id=?", (f'{previous_session(trade)}-14:45-{CODES[0]}',))
        assert not window.calibration(db, DAY)
        remaining = window.calibration(db, DAY, minimum_days=model.CALIBRATION_DAYS - 1)
        assert len(remaining) == (model.CALIBRATION_DAYS - 1) * len(CODES)
        assert not any(r[0] == str(trade) for r in remaining)


def test_calibration_reconciles_prices_before_both_votes_and_uses_only_known_actions(mixed_opening):
    auto, _, _ = mixed_opening
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    verification = ActionVerificationStore(auto.service.store)
    check = END + timedelta(days=1)
    through = check + timedelta(hours=1)
    for i, code in enumerate(CODES):
        if i == 4:
            continue
        verification.save({'status': 'COVERED', 'instrumentCode': code, 'source': BaostockActionProvider.source,
                           'fromDate': DAY, 'throughDate': DAY, 'exDates': [DAY] if i == 3 else []}, check)
    verification.save({'status': 'COVERED', 'instrumentCode': CODES[5], 'source': BaostockActionProvider.source,
                       'fromDate': DAY, 'throughDate': DAY, 'exDates': [DAY]}, through)
    with auto.service.store.connect() as db:
        for cutoff, group in plan['groups'].items():
            for row in group['rows']:
                if cutoff == '14:30' and row['code'] == CODES[1]:
                    continue
                net = -.12 if cutoff == '14:45' and row['code'] == CODES[0] else .12
                outcome(db, row['reportId'], DAY + 'T10:03:00', net)
                if cutoff == '14:45' and row['code'] == CODES[2]:
                    # Same raw 11.22 exit reconstructed from another entry.
                    db.execute("UPDATE overnight_outcome SET payload=json_set(payload,"
                               "'$.targets[0].proxyEntryPrice', 11., '$.targets[0].actualNetReturn', .018)"
                               " WHERE prediction_id=?", (row['reportId'],))
        priors, votes = opening_direction.HorizonInputs(), {}
        sample = window._calibration_day(db, DAY, through, plan['groups'], plan, priors, votes)
        assert {r[1] for r in sample} == {CODES[1], CODES[2], CODES[4], CODES[5]}
        assert all(r[3] == .02 for r in sample)
        assert {r[1] for r in votes['14:30']} == {CODES[2], CODES[5]}
        assert {r[1] for r in votes['14:45']} == {CODES[1], CODES[2], CODES[5]}
        assert (DAY, CODES[0]) not in priors.opening_positions
        later = window._calibration_day(db, DAY, through + timedelta(seconds=1), plan['groups'], plan,
                                        opening_direction.HorizonInputs(), None)
        assert {r[1] for r in later} == {CODES[1], CODES[2], CODES[4]}
        db.execute('ALTER TABLE overnight_action_verification RENAME TO previous_actions')
        legacy_votes = {}
        legacy = window._calibration_day(db, DAY, through, plan['groups'], plan,
                                         opening_direction.HorizonInputs(), legacy_votes)
        assert {r[1] for r in legacy} == set(CODES[1:]) and not legacy_votes


def test_direction_is_frozen_reverified_and_legacy_quotes_stay_unpaired(mixed_opening):
    auto, now, _ = mixed_opening
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    quote = auto.store.get(window.quote_key(DAY, CODES[0]))
    assert 0 < quote['cohortProbability'] < 1 and window.verified_quote(plan, CODES[0], quote, END)
    assert 0 < quote['activityProbability'] < 1 and quote['probability'] == quote['baseProbability']
    assert 0 < quote['typicalProbability'] < 1
    assert plan['directionSelection']['days'] == 0  # Replayed calibration bars never vote.
    changed = {k: v for k, v in quote.items() if k != 'fingerprint'}
    assert not window.verified_quote(plan, CODES[0], window.seal({**changed, 'typicalProbability': 0.}), END)
    del changed['typicalProbability']
    assert not window.verified_quote(plan, CODES[0], window.seal(changed), END)
    prior = {k: v for k, v in plan.items() if k != 'fingerprint'}
    activity = {k: v for k, v in plan['activityModel'].items() if k != 'typical'}
    old = window.seal({**prior, 'activityModel': activity})
    assert window.valid_plan(old, DAY, END)
    assert window.verified_quote(old, CODES[0], window.seal({**changed, 'planId': old['fingerprint']}), END)
    stale = {**plan['activityModel']['typical'], 'version': 'old'}
    assert not window.valid_plan(window.seal({**prior, 'activityModel': {**activity, 'typical': stale}}), DAY, END)
    changed['typicalProbability'] = quote['typicalProbability']
    assert not window.verified_quote(plan, CODES[0], window.seal({**changed, 'activityProbability': 0.}), END)
    assert not window.verified_quote(plan, CODES[0], window.seal({**changed, 'cohortProbability': 0.}), END)
    del changed['cohortProbability']
    assert not window.verified_quote(plan, CODES[0], window.seal(changed), END)
    del changed['activityProbability']
    del changed['typicalProbability']
    del changed['baseProbability']
    removed = ('activityModel', 'cohortModel', 'directionSelection', 'fingerprint')
    legacy = window.seal({k: v for k, v in plan.items() if k not in removed})
    assert window.valid_plan(legacy, DAY, END)
    assert window.verified_quote(legacy, CODES[0], window.seal({**changed, 'planId': legacy['fingerprint']}), END)
    with auto.service.store.connect() as db:
        pending = review.report(db, now[0] + timedelta(seconds=5), count=1)
        locked = review.report(db, END, count=1)
        for group in pending['groups']:
            assert group['direction']['cohort']['selected'] == 0
        for group in locked['groups']:
            assert group['direction']['cohort']['selected'] == 1
            assert group['direction']['cohort']['brier'] is None
            assert group['windows'][0]['rows'][0]['cohortRank'] == 1
        outcome(db, locked['groups'][0]['windows'][0]['rows'][1]['reportId'], DAY + 'T10:01:00', .2)
        stats = review.report(db, START.replace(hour=11), count=1)['groups'][0]['direction']
        assert stats['samples'] == 1 and stats['cohort']['settled'] == 0


def test_direction_comparison_ignores_unpaired_and_never_refills_missing_exits():
    def row(p, q, move, verified=True):
        return {'probability': p, 'cohortProbability': q, 'actualMove': move,
                'verified': verified, 'status': 'MISSING_EXIT' if move is None else 'SETTLED'}

    old = {'status': 'SETTLED', 'probability': 1., 'actualMove': .5}
    assert review.compare_direction([{'rows': [old]}]) is None
    rows = [row(.9, .1, None), row(.5, .9, .01), row(.8, .5, .001, False), row(.3, .6, 0.),
            row(.2, .8, -.01), row(.5, .1, 0.), row(.5, .4, 0.), row(.5, .3, 0.), old]
    opening_direction.rank(rows)
    result = review.compare_direction([{'rows': rows}, {'rows': [row(.5, .6, .03)]}])
    base, cohort = result['base'], result['cohort']
    assert (result['samples'], result['verified'], result['up'], result['recovered'], result['lost']) == (8, 7, 3, 2, 1)
    assert (base['selected'], base['settled'], base['winners']) == (2, 1, 1)
    assert (cohort['selected'], cohort['settled'], cohort['strong'], cohort['drops']) == (2, 2, 1, 1)
    assert (cohort['hits'], cohort['strongHits'], cohort['missed'], cohort['falseAlarms']) == (2, 2, 1, 2)
    assert cohort['correct'] == cohort['verifiedCorrect'] == 5
    assert cohort['brier'] == pytest.approx(((.01 + .25 + .36 + .64 + .01 + .16 + .09) / 7 + .16) / 2)


def test_extremes_share_history_require_all_classes_and_exclude_future(opening):
    auto, _, _ = opening
    with auto.service.store.connect() as db:
        rows = list(model.history(db, CODES, DAY))
    assert opening_extremes.fit(rows, DAY) is None
    moves = dict(zip(CODES, [-.01, .01, 0., 0., 0., 0.]))
    samples = [(d, c, x, moves[c]) for d, c, x, _ in rows]
    fit = opening_extremes.fit(samples, DAY)
    assert fit['trainingId'] == model.fit(samples, DAY)['trainingId']
    assert fit['strongPrior'] == pytest.approx(1 / 6)
    assert fit == opening_extremes.fit(samples[::-1] + [(DAY, CODES[1], [], 1.)], DAY)
    with pytest.raises(ValueError, match='Duplicate'):
        opening_extremes.fit(samples + [samples[0]], DAY)
    assert opening_extremes.fit([r for r in samples if r[1] != CODES[0]], DAY) is None


def test_extremes_are_sealed_with_opening_quote_and_compared_only_after_close(opening):
    auto, now, _ = opening
    with auto.service.store.connect() as db:
        for code, close, net in ((CODES[0], 11.5, .15), (CODES[1], 10.5, .098)):
            db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.high',12,'$.low',10,'$.close',?)
                          WHERE code=? AND substr(ended_at,12,5)='10:00'""", (close, code))
            db.execute("""UPDATE overnight_outcome SET payload=json_set(payload,'$.targets[0].actualNetReturn',?)
                          WHERE prediction_id LIKE ?""", (net, '%' + code))
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    record = auto.store.get(window.quote_key(DAY, CODES[0]))
    assert window.valid_plan(plan, DAY, END) and window.verified_quote(plan, CODES[0], record, END)
    assert 0 < record['strongProbability'] < 1 - record['dropProbability'] < 1
    assert record['strongPrior'] == pytest.approx(1 / 6)
    for field in opening_extremes.FIELDS:
        bad = {k: v for k, v in record.items() if k not in ('fingerprint', field)}
        assert not window.verified_quote(plan, CODES[0], window.seal(bad), END)
        assert not window.verified_quote(plan, CODES[0], window.seal({**bad, field: None}), END)
    bad_plan = {k: v for k, v in plan.items() if k != 'fingerprint'}
    bad_plan['extremeModel'] = {**plan['extremeModel'], 'trainingId': 'other'}
    assert not window.valid_plan(window.seal(bad_plan), DAY, END)
    with auto.service.store.connect() as db:
        early = review.report(db, now[0] + timedelta(seconds=1), count=1)['groups'][0]
        assert 'extremes' not in early and 'strongRank' not in early['windows'][0]['rows'][0]
        locked = review.report(db, END, count=1)['groups'][0]
        assert locked['extremes']['brier'] is None
        assert locked['extremes']['quarter']['trial']['alerts'] == 1
        assert locked['windows'][0]['rows'][0]['strongRank'] == 1
        outcome(db, locked['windows'][0]['rows'][1]['reportId'], DAY + 'T10:01:00', .2)
        scored = review.report(db, START.replace(hour=11), count=1)['groups'][0]['extremes']
        assert scored['strong'] == 1 and scored['quarter']['trial']['settled'] == 0


def test_extreme_comparison_separates_strict_signals_from_volatility_and_counts_missing_slots():
    def row(up, down, actual, direction=.5):
        return {'strongProbability': up, 'dropProbability': down, 'strongPrior': .2,
                'cohortProbability': direction, 'actualMove': actual, 'verified': True,
                'status': 'SETTLED' if actual is not None else 'MISSING_EXIT'}

    batch = [row(.45, .45, -.01), row(.4, .3, .01), row(.32, .1, None), row(.2, .1, 0., .8),
             row(.3, .6, .009, .7), row(.1, .1, .01), row(.1, .2, 0.), row(.1, .1, .002)]
    second = [row(.2, .1, .01)]
    assert opening_extremes.compare([{'rows': batch}]) is None
    opening_extremes.mark(batch)
    opening_extremes.mark(second)
    stats = opening_extremes.compare([{'rows': batch}, {'rows': second}, {'rows': [{'probability': .9}]}])
    assert stats['samples'] == 8 and stats['strong'] == 3 and stats['days'] == 2
    assert stats['trial']['alerts'] == stats['direction']['alerts'] == 2
    assert stats['trial']['settled'] == stats['trial']['hits'] == 1
    assert stats['direction']['falseAlarms'] == 2 and stats['direction']['nonUp'] == 1
    assert stats['quarter']['trial']['hits'] == 1 and stats['quarter']['trial']['drops'] == 1
    assert stats['quarter']['swing']['hits'] == 0 and stats['quarter']['direction']['alerts'] == 2
    assert stats['priorBrier'] == pytest.approx(((.64 * 2 + .04 * 5) / 7 + .64) / 2)


def test_activity_uses_only_prior_sessions_and_does_not_carry_stale_returns(opening):
    auto, _, _ = opening
    code = CODES[0]
    last = str(previous_session(START.date()))
    with auto.service.store.connect() as db:
        def reference():
            return dict(opening_activity.references(db, {code: {DAY}}))[DAY, code]

        before = reference()
        assert before[0] == pytest.approx(10.9 / 10.975 - 1)
        for stamp in ('09:35', '10:00'):
            db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                       (code, f'{DAY}T{stamp}:00', price(DAY, stamp, 18.).model_dump_json()))
        assert before == reference()
        db.execute('DELETE FROM overnight_minute WHERE code=? AND ended_at=?', (code, last + 'T10:00:00'))
        assert reference() == (None, before[1], before[2])


def test_typical_uses_median_of_prior_pairs_and_requires_exact_prior_amount(opening):
    auto, _, _ = opening
    code = CODES[0]
    last = str(previous_session(START.date()))
    with auto.service.store.connect() as db:
        def reference():
            refs = {}
            list(opening_activity.references(db, {code: {DAY}}, typical=refs))
            return refs.get((DAY, code))

        before = reference()
        assert before == pytest.approx((1.e7, 10.9 / 10.975 - 1))
        db.execute('UPDATE overnight_minute SET payload=? WHERE code=? AND ended_at=?',
                   (price(last, '10:00', 16.).model_dump_json(), code, last + 'T10:00:00'))
        assert reference() == before
        db.execute('DELETE FROM overnight_minute WHERE code=? AND ended_at=?', (code, last + 'T09:35:00'))
        assert reference() is None


def test_activity_replay_matches_live_fit_without_using_todays_result(opening):
    auto, _, _ = opening
    end = START.replace(hour=11)
    with auto.service.store.connect() as db:
        db.execute("UPDATE overnight_outcome SET payload=json_set(payload,'$.targets[0].actualNetReturn',0.2)"
                   " WHERE prediction_id LIKE ?", ('%' + CODES[0],))
        plan = window.prepare(db, DAY)
        candidate = plan['groups']['14:30']['rows'][0]
        code = candidate['code']
        bar = price(DAY, '09:35')
        current = window.forecast(plan, code, bar)
        assert all(value <= 0. for value in plan['activityModel']['coef'])
        assert opening_activity.predict(plan['activityModel'], 'missing', bar, .41) == .41
        typical = plan['activityModel']['typical']
        assert opening_activity.predict_typical(typical, 'missing', bar, .41) == .41
        higher = bar.model_copy(update={'amount': bar.amount * 2})
        assert opening_activity.predict_typical(typical, code, higher, .41) < current['typicalProbability']
        db.execute('INSERT INTO overnight_minute VALUES(?,?,?)', (code, DAY + 'T09:35:00', bar.model_dump_json()))
        outcome(db, candidate['reportId'], DAY + 'T10:01:00', .2)
        assert plan == window.prepare(db, DAY)
        archive = []
        study = opening_accuracy.evaluate(db, end, archive, count=1)
        assert study['origin'] == 'RESEARCH_REPLAY'
        assert study['groups'][0]['fullHistory']['samples'] == 1
        assert archive[0]['quotes'][code]['activityProbability'] == current['activityProbability']
        assert archive[0]['quotes'][code]['typicalProbability'] == current['typicalProbability']
        assert study['groups'][0]['fullHistory']['typicalComparison']['samples'] == 1
        assert archive[0]['baseline']['through'] < DAY
        assert not review.report(db, end, count=1)['groups']


def test_forward_selection_requires_persistent_paired_gain_and_rechecks_today():
    rows = []
    for i in range(8):
        day = f'2026-12-{i + 1:02d}'
        for k, code in enumerate(CODES):
            rows.append((day, code, .01 if k < 3 else 0., {
                'baseProbability': .49, 'cohortProbability': .51,
                'activityProbability': .6 if k < 3 else .4}))
    assert opening_direction.select(rows, '2026-12-08')['field'] == 'baseProbability'
    chosen = opening_direction.select(rows, DAY)
    assert chosen['field'] == 'activityProbability' and chosen['samples'] == 48
    assert chosen['scores']['activityProbability']['withoutBest'] == 21
    assert chosen == opening_direction.select(rows + [(DAY, CODES[0], 0., {})], DAY)
    with pytest.raises(ValueError, match='Duplicate'):
        opening_direction.select(rows + [rows[0]], DAY)
    once = [(d, c, y, p if d.endswith('01') else {**p, 'activityProbability': .49}) for d, c, y, p in rows]
    assert opening_direction.select(once, DAY)['field'] == 'baseProbability'
    # Winning more directions by being overconfident on the mistakes must not qualify.
    overconfident = [(d, c, y, {**p, 'activityProbability': 1. if c in CODES[:5] else 0.}) for d, c, y, p in rows]
    assert opening_direction.select(overconfident, DAY)['field'] == 'baseProbability'


@pytest.mark.parametrize('with_close', [False, True])
def test_balanced_direction_freezes_both_forecasts_and_rechecks_source(opening, with_close):
    auto, _, _ = opening
    with auto.service.store.connect() as db:
        db.execute("UPDATE overnight_outcome SET payload=json_set(payload,'$.targets[0].actualNetReturn',0.2)"
                   " WHERE prediction_id LIKE ?", ('%' + CODES[0],))
        if with_close:
            # Positive training examples for the first stock have both prices in the lower half.
            db.execute("""UPDATE overnight_minute SET payload=json_set(payload, '$.high', 11.3,
                          '$.volume', 1.e7 / CASE WHEN code=? THEN 11.0 ELSE 11.1 END)
                          WHERE substr(ended_at,12,5)='09:35'""", (CODES[0],))
        for report_id, raw in db.execute('SELECT id,payload FROM overnight_prediction').fetchall():
            report = json.loads(raw)
            if report['instrumentCode'] == CODES[-1]:
                continue
            expected = .03 if report['cutoff'] == '14:45' else .01
            report['targets'].append({'target': 'OPEN', 'joint': {'status': 'AVAILABLE', 'expectedNetReturn': expected}})
            if with_close and report['cutoff'] == '14:30':
                report['targets'].append({'target': 'CLOSE', 'joint': {'status': 'AVAILABLE', 'expectedNetReturn': .02}})
                for item in report['targets']:
                    item['factorForecast'] = {'status': 'RESEARCH', 'expectedNetReturn': 0.}
                if report['instrumentCode'] == CODES[1]:
                    del report['targets'][-1]['factorForecast']
            db.execute('UPDATE overnight_prediction SET payload=? WHERE id=?', (json.dumps(report), report_id))
        for stamp in ('14:30', '15:00'):
            anchor = price(previous_session(START.date()), stamp, 11.6)
            db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                       (CODES[0], anchor.ended_at.isoformat(), anchor.model_dump_json()))
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    baseline = plan['cohortModel']
    balance = baseline['balance']
    assert balance['samples'] == model.CALIBRATION_DAYS * (len(CODES) - 1)
    assert balance['references'][CODES[0]] == pytest.approx(-.02)
    assert balance['references'][CODES[1]] == pytest.approx(-.01)
    assert CODES[-1] not in balance['references']
    assert balance['coef'] < 0 and balance['cohortId'] == baseline['trainingId']
    code = CODES[0]
    quote = auto.store.get(window.quote_key(DAY, code))
    assert window.verified_quote(plan, code, quote, END)
    assert quote['probability'] == quote['baseProbability']
    missing = auto.store.get(window.quote_key(DAY, CODES[-1]))
    assert missing['balancedProbability'] == opening_direction.predict({**baseline, 'bias': 0.}, price(DAY, '09:35'))
    if with_close:
        assert baseline['confirmation']['references'][code] == pytest.approx([-.01, .02])
        fusion = baseline['fusion']
        assert fusion['spread']['references'][code] == pytest.approx(-.0175)
        assert fusion['curve']['references'][code] == pytest.approx([-.005, .01])
        rebound = baseline['rebound']
        assert rebound['coef'] < 0 and rebound['days'] == model.CALIBRATION_DAYS
        assert rebound['samples'] == len(CODES) * model.CALIBRATION_DAYS
        assert quote['reboundProbability'] == quote['fusedProbability']
        assert quote['persistenceProbability'] == quote['reboundProbability']
        assert missing['persistenceProbability'] > missing['reboundProbability']
        assert quote['gapProbability'] > quote['persistenceProbability']
        assert missing['gapProbability'] == missing['persistenceProbability']
        assert quote['flatAdjustedProbability'] < quote['gapProbability']
        assert quote[opening_ceiling.FIELD] == quote[model.BLEND]
        guarded = {k: v for k, v in quote.items() if k not in (opening_ceiling.FIELD, 'fingerprint')}
        assert not window.verified_quote(plan, code, window.seal(guarded), END)
        assert not window.verified_quote(plan, code, window.seal({**guarded, opening_ceiling.FIELD: .9}), END)
        altered = {k: v for k, v in plan.items() if k != 'fingerprint'}
        activity = altered['activityModel']
        stale = {**activity['ceiling'], 'session': DAY}
        altered['activityModel'] = {**activity, 'ceiling': stale}
        assert not window.valid_plan(window.seal(altered), DAY, END)
        altered['activityModel'] = {k: v for k, v in activity.items() if k != 'ceiling'}
        no_guard = window.seal(altered)
        assert window.valid_plan(no_guard, DAY, END)
        assert window.verified_quote(no_guard, code, window.seal({**guarded, 'planId': no_guard['fingerprint']}), END)
        earlier = {k: v for k, v in quote.items() if k not in ('flatAdjustedProbability', 'fingerprint')}
        assert not window.verified_quote(plan, code, window.seal(earlier), END)
        assert not window.verified_quote(plan, code, window.seal({**earlier, 'flatAdjustedProbability': .99}), END)
        edited = {k: v for k, v in quote.items() if k not in ('gapProbability', 'fingerprint')}
        assert not window.verified_quote(plan, code, window.seal(edited), END)
        assert not window.verified_quote(plan, code, window.seal({**edited, 'gapProbability': .99}), END)
        assert window.verified_quote(plan, CODES[-1], missing, END)
        changed = {k: v for k, v in missing.items() if k not in ('persistenceProbability', 'fingerprint')}
        assert not window.verified_quote(plan, CODES[-1], window.seal(changed), END)
        old = {k: v for k, v in plan.items() if k != 'fingerprint'}
        old['cohortModel'] = {k: v for k, v in baseline.items() if k != 'flat'}
        gap_plan = window.seal(old)
        assert window.valid_plan(gap_plan, DAY, END)
        prior_quote = window.seal({**earlier, 'planId': gap_plan['fingerprint']})
        assert window.verified_quote(gap_plan, code, prior_quote, END)
        old['activityModel'] = altered['activityModel']
        del edited[opening_ceiling.FIELD]
        del changed[opening_ceiling.FIELD]
        old['cohortModel'] = {k: v for k, v in baseline.items() if k not in ('gap', 'flat')}
        del edited['flatAdjustedProbability']
        prior = window.seal(old)
        assert window.valid_plan(prior, DAY, END)
        assert window.verified_quote(prior, code, window.seal({**edited, 'planId': prior['fingerprint']}), END)
        old['cohortModel'] = {k: v for k, v in baseline.items() if k not in ('persistence', 'gap', 'flat')}
        del changed['gapProbability']
        del changed['flatAdjustedProbability']
        old = window.seal(old)
        assert window.valid_plan(old, DAY, END)
        old_quote = window.seal({**changed, 'planId': old['fingerprint']})
        assert window.verified_quote(old, CODES[-1], old_quote, END)
        measured = price(DAY, '09:35', 10.85).model_copy(update={'volume': 1.e7 / 10.84})
        revised = window.snapshot(plan, code, measured, quote['source'], START, START, START)
        assert revised['reboundProbability'] > revised['fusedProbability']
        assert window.verified_quote(plan, code, revised, END)
        altered = {k: v for k, v in revised.items() if k != 'fingerprint'}
        altered['bar'] = {**altered['bar'], 'volume': None}
        assert not window.verified_quote(plan, code, window.seal(altered), END)
        assert code in fusion['paired'] and CODES[1] not in fusion['paired']
        assert quote['fusedProbability'] <= quote['confirmedProbability']
        fallback = auto.store.get(window.quote_key(DAY, CODES[1]))
        assert fallback['fusedProbability'] == fallback['confirmedProbability']
        assert missing['fusedProbability'] == missing['confirmedProbability']
        changed = {k: v for k, v in quote.items() if k not in ('fusedProbability', 'fingerprint')}
        assert not window.verified_quote(plan, code, window.seal(changed), END)
        assert not window.verified_quote(plan, code, window.seal({**changed, 'fusedProbability': 1.}), END)
        assert quote['confirmedProbability'] <= quote['balancedProbability']
        assert missing['confirmedProbability'] == missing['balancedProbability']
        changed = {k: v for k, v in quote.items() if k not in ('confirmedProbability', 'fingerprint')}
        assert not window.verified_quote(plan, code, window.seal(changed), END)
        assert not window.verified_quote(plan, code, window.seal({**changed, 'confirmedProbability': 1.}), END)
    else:
        assert 'confirmation' not in baseline and 'confirmedProbability' not in quote
    altered = {k: v for k, v in quote.items() if k not in ('balancedProbability', 'fingerprint')}
    assert not window.verified_quote(plan, code, window.seal(altered), END)
    assert not window.verified_quote(plan, code, window.seal({**altered, 'balancedProbability': 0.}), END)
    with auto.service.store.connect() as db:
        end = START.replace(hour=11)
        report_id = f'{previous_session(START.date())}-14:30-{code}'
        for symbol in (code, CODES[-1]):
            outcome(db, f'{previous_session(START.date())}-14:30-{symbol}', DAY + 'T10:01:00', .2)
            db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                       (symbol, DAY + 'T09:35:00', price(DAY, '09:35').model_dump_json()))
        archive = []
        replay = opening_accuracy.evaluate(db, end, archive, count=1)
        assert archive[0]['baseline']['balance'] == balance
        assert archive[0]['quotes'][code]['balancedProbability'] == quote['balancedProbability']
        result = review.report(db, end, count=1)['groups'][0]['accuracy']['balancedComparison']
        assert result['samples'] == 2 and result['fallbacks'] == 1
        assert result['balanced']['hits'] + result['balanced']['misses'] == 2
        assert result['balanced'] == replay['groups'][0]['fullHistory']['balancedComparison']['balanced']
        if with_close:
            paired = review.report(db, end, count=1)['groups'][0]['accuracy']['confirmedComparison']
            assert paired['previous'] == result['balanced'] and paired['fallbacks'] == 1
            assert archive[0]['quotes'][code]['confirmedProbability'] == quote['confirmedProbability']
            fused = review.report(db, end, count=1)['groups'][0]['accuracy']['fusedComparison']
            assert fused['previous'] == paired['confirmed'] and fused['fallbacks'] == 1
            replayed = replay['groups'][0]['fullHistory']['fusedComparison']
            # Only the two settled symbols have archived bars. All six were quoted live.
            assert fused['quotes'] == len(CODES) and replayed['quotes'] == 2
            assert fused == {**replayed, 'quotes': len(CODES)}
            rebound = review.report(db, end, count=1)['reboundByStock'][0]['comparison']
            assert rebound['fallbacks'] == rebound['samples'] == 2
            assert rebound['previous'] == rebound['rebound']
            assert rebound == replay['reboundByStock'][0]['comparison']
            persistence = review.report(db, end, count=1)['persistenceByStock'][0]['comparison']
            assert persistence['previous'] == rebound['rebound']
            assert persistence['fallbacks'] == 0 and persistence['raisedProbabilities'] == 1
            assert persistence == replay['persistenceByStock'][0]['comparison']
            gap = review.report(db, end, count=1)['gapByStock'][0]['comparison']
            assert gap['previous'] == persistence['persistence']
            assert gap['fallbacks'] == gap['raisedProbabilities'] == 1
            assert gap == replay['gapByStock'][0]['comparison']
            flat = review.report(db, end, count=1)['flatByStock'][0]['comparison']
            assert flat['previous'] == gap['gap']
            assert flat == replay['flatByStock'][0]['comparison']
            assert archive[0]['quotes'][code]['fusedProbability'] == quote['fusedProbability']
            db.execute("UPDATE overnight_prediction SET payload=json_set(payload,'$.targets[2].factorForecast.expectedNetReturn',0.3)"
                       " WHERE id=?", (report_id,))
            assert review.report(db, end, count=1)['skipped'][0]['reason'] == 'UNVERIFIED'
            db.execute("UPDATE overnight_prediction SET payload=json_set(payload,'$.targets[2].factorForecast.expectedNetReturn',0.0)"
                       " WHERE id=?", (report_id,))
            assert review.report(db, end, count=1)['groups']
            db.execute("UPDATE overnight_prediction SET payload=json_set(payload,'$.targets[2].joint.expectedNetReturn',0.3)"
                       " WHERE id=?", (report_id,))
            assert review.report(db, end, count=1)['skipped'][0]['reason'] == 'UNVERIFIED'
        db.execute("UPDATE overnight_prediction SET payload=json_set(payload,'$.targets[1].joint.expectedNetReturn',0.4)"
                   " WHERE id=?", (report_id,))
        assert review.report(db, end, count=1)['skipped'][0]['reason'] == 'UNVERIFIED'


def test_balance_ignores_future_forecasts_and_single_class_training(opening):
    auto, _, _ = opening
    with auto.service.store.connect() as db:
        sample = window.calibration(db, DAY)
    rows = [(d, c, x, 1. if c == CODES[0] else y) for d, c, x, y in sample]
    one_side = {(d, c): i for i, (d, c, _, _) in enumerate(rows) if c != CODES[0]}
    priors = opening_direction.HorizonInputs(one_side)
    assert 'balance' not in opening_direction.fit(rows, DAY, priors=priors)
    spreads = {**one_side, **{(d, CODES[0]): -.2 for d, _, _, _ in rows}}
    priors = opening_direction.HorizonInputs(spreads, {k: [v, -v] for k, v in spreads.items()})
    fitted = opening_direction.fit(rows, DAY, priors=priors)
    assert fitted['confirmation']['samples'] == len(rows)
    spreads['2026-12-22', CODES[0]] = 5.
    priors.curves['2026-12-22', CODES[0]] = [10., -5.]
    assert fitted == opening_direction.fit(rows[::-1], DAY, priors=priors)
    spreads[DAY, CODES[0]] = 2.
    current = opening_direction.fit(rows, DAY, priors=priors)['balance']
    assert current == {**fitted['balance'], 'references': {CODES[0]: 2.}}


def test_selection_checks_each_cutoff_and_never_invents_missing_forward_probabilities():
    rows = []
    for i in range(8):
        for k, code in enumerate(CODES):
            rows.append((f'2026-12-{i + 1:02d}', code, .01 if k < 3 else 0., {
                'baseProbability': .49, 'cohortProbability': .49, 'activityProbability': .49,
                'typicalProbability': .6 if k < 4 else .4}))
    assert opening_direction.select(rows, DAY)['field'] == 'baseProbability'
    paired = {'14:30': rows, '14:45': rows}
    fields = opening_direction.FIELDS
    chosen = opening_direction.select(rows, DAY, by_cutoff=paired, fields=fields)
    assert chosen['field'] == 'typicalProbability' and chosen['samples'] == 48
    assert chosen['byCutoff']['14:45']['correct']['typicalProbability'] == 40
    paired['14:45'] = [r for r in rows if r[1] in CODES[3:]]
    assert opening_direction.select(rows, DAY, by_cutoff=paired, fields=fields)['field'] == 'baseProbability'
    del rows[0][3]['typicalProbability']
    assert 'typicalProbability' not in opening_direction.select(rows, DAY, fields=fields)['scores']
    for _, _, move, predictions in rows:
        predictions['balancedProbability'] = .6 if move > 0 else .4
    assert opening_direction.select(rows, DAY, by_cutoff=paired, fields=fields)['field'] == 'balancedProbability'
    del rows[-1][3]['balancedProbability']
    assert opening_direction.select(rows, DAY, by_cutoff=paired, fields=fields)['field'] == 'baseProbability'


def test_confirmation_needs_multiple_days_of_improvement_over_unfiltered_calls():
    rows = []
    for day in range(1, 9):
        for i, code in enumerate(CODES):
            p = .6 if i < 3 else .4
            rows.append((f'2026-12-{day:02d}', code, .01 if i < 3 else 0.,
                         {'baseProbability': .49, 'cohortProbability': .49, 'activityProbability': .49,
                          'balancedProbability': p, 'confirmedProbability': p}))

    def choice():
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS)['field']

    rows[4][3]['balancedProbability'] = .6
    assert choice() == 'balancedProbability'
    rows[10][3]['balancedProbability'] = .6
    assert choice() == 'confirmedProbability'
    del rows[0][3]['confirmedProbability']
    assert choice() == 'balancedProbability'


def test_dual_confirmation_needs_paired_forward_gains_over_three_horizon_model():
    rows = []
    for day in range(1, 9):
        for i, code in enumerate(CODES):
            p = .6 if i < 3 else .4
            rows.append((f'2026-12-{day:02d}', code, .01 if i < 3 else 0.,
                         {'baseProbability': .49, 'cohortProbability': .49, 'activityProbability': .49,
                          'balancedProbability': p, 'confirmedProbability': p, 'fusedProbability': p}))

    def select():
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS, by_cutoff={'14:30': rows})

    for i in (4, 10):
        rows[i][3]['balancedProbability'] = .6
    rows[4][3]['confirmedProbability'] = .6
    assert select()['field'] != 'fusedProbability'
    rows[10][3]['confirmedProbability'] = .6
    assert select()['field'] == 'fusedProbability'
    assert select()['scores']['fusedProbability']['withoutBestVsConfirmed'] == 1
    del rows[0][3]['fusedProbability']
    assert 'fusedProbability' not in select()['scores']


def test_opening_position_requires_real_volume_and_same_side_of_midpoint():
    def position(close, mean):
        bar = MinuteBar(ended_at=f'{DAY}T09:35', open=10., high=12., low=8., close=close,
                        amount=mean * 1000., volume=1000.)
        return opening_direction.opening_position(bar)

    assert position(8., 9.) == position(9., 8.) == -.25
    assert position(11., 12.) == .25
    assert position(9., 11.) == position(10., 8.) == 0.
    assert position(9., 12.01) is None
    assert opening_direction.opening_position(price(DAY, '09:35')) is None


def test_rebound_fits_only_mature_days_and_rejects_contrary_slope():
    sample = [(f'2026-12-{d:02d}', c, [], .01 if i < 3 else 0.)
              for d in range(1, 9) for i, c in enumerate(CODES)]
    positions = {(d, c): .25 if y > 0 else -.25 for d, c, _, y in sample}
    fitted = opening_direction.fit_rebound(sample, DAY, positions, 'original')
    assert fitted['coef'] == 0. and fitted['references'] == {}
    positions[DAY, CODES[0]] = -.5
    assert opening_direction.fit_rebound(sample + [(DAY, CODES[0], [], .02)], DAY, positions, 'original') == fitted
    del positions['2026-12-01', CODES[0]]
    fallback = opening_direction.fit_rebound(sample, DAY, positions, 'original')
    assert fallback['status'] == 'INSUFFICIENT' and fallback['days'] == 7
    assert opening_direction.valid_rebound(fallback, 'original')
    measured = price(DAY, '09:35', 10.85).model_copy(update={'volume': 1.e7 / 10.84})
    assert opening_direction.rebound_input(fallback, measured) is None
    assert opening_direction.rebound_input(fitted, measured) < 0
    assert not opening_direction.valid_rebound({**fallback, 'coef': -.1}, 'original')
    assert not opening_direction.valid_rebound(fitted, 'other')
    assert not opening_direction.valid_rebound({**fitted, 'coef': .1}, 'original')


def test_rebound_requires_incremental_forward_gain_on_multiple_days():
    rows = []
    for day in range(1, 9):
        for i, code in enumerate(CODES):
            p = .6 if i < 3 else .4
            rows.append((f'2026-12-{day:02d}', code, .01 if i < 3 else 0.,
                         {'baseProbability': .49, 'cohortProbability': .49, 'activityProbability': .49,
                          'balancedProbability': .49, 'confirmedProbability': .49,
                          'fusedProbability': p, 'reboundProbability': p}))

    def select():
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS, by_cutoff={'14:45': rows})

    rows[0][3]['fusedProbability'] = .49
    assert select()['field'] == 'fusedProbability'
    rows[6][3]['fusedProbability'] = .49
    assert select()['field'] == 'reboundProbability'
    assert select()['scores']['reboundProbability']['withoutBestVsFused'] == 1
    del rows[0][3]['reboundProbability']
    assert 'reboundProbability' not in select()['scores']


def test_gap_needs_two_prior_prices_and_a_discount_at_both_open_and_first_close(opening):
    auto, _, _ = opening
    prior = previous_session(START.date())
    with auto.service.store.connect() as db:
        def save(code, stamp, bar, table='overnight_minute'):
            db.execute(f'INSERT INTO {table} VALUES(?,?,?)', (code, stamp, bar.model_dump_json()))

        for at, value in (('14:30', 11.6), ('15:00', 12.)):
            bar = price(prior, at, value)
            stamp = bar.ended_at.isoformat()
            save(CODES[0], stamp, bar)
            save(CODES[1], stamp, bar, 'overnight_historical_minute')
            save(CODES[2], stamp, bar.model_copy(update={'amount': 0.}))
            save(CODES[3], stamp, price(DAY, at, value))
            save(CODES[4], f'{DAY}T{at}:00', price(DAY, at, value))
        frozen = opening_gap.freeze(db, DAY, CODES, 'original')
    # A partial live day cannot borrow a closing bar from history.
    assert frozen['references'] == {CODES[0]: [11.6, 12.]}
    assert opening_gap.valid(frozen, DAY, CODES, 'original')
    assert not opening_gap.valid({**frozen, 'session': DAY}, DAY, CODES, 'original')
    assert not opening_gap.valid(frozen, DAY, CODES[1:], 'original')
    assert not opening_gap.valid(frozen, DAY, CODES, 'other')
    assert not opening_gap.valid({**frozen, 'references': {}}, DAY, CODES, 'original')
    bar = price(DAY, '09:35')
    assert 0 < opening_gap.adjustment(frozen, CODES[0], bar) < .15
    assert opening_gap.adjustment(frozen, CODES[1], bar) == 0
    recovered = price(DAY, '09:35', 11.5)
    assert opening_gap.adjustment(frozen, CODES[0], recovered) == 0
    selloff = recovered.model_copy(update={'open': 11.5, 'close': 11.})
    assert opening_gap.adjustment(frozen, CODES[0], selloff) == 0
    assert opening_gap.adjustment(frozen, CODES[0], price(DAY, '09:35', 10.7)) == pytest.approx(.15)


def test_stock_persistence_uses_two_disjoint_windows_before_today_and_counts_flat_as_non_up():
    def history(older, recent):
        moves = [True] * older + [False] * (60 - older) + [True] * recent + [False] * (20 - recent)
        return [(str(START.date() - timedelta(days=80 - i)), CODES[0], [], .01 if up else 0.)
                for i, up in enumerate(moves)]

    rows = history(31, 12)
    fitted = opening_persistence.fit(rows, DAY, 'original')
    assert opening_persistence.valid(fitted, DAY, 'original', CODES)
    assert not opening_persistence.valid(fitted, DAY, 'other', CODES)
    assert not opening_persistence.valid(fitted, rows[-1][0], 'original', CODES)
    assert not opening_persistence.valid(fitted, DAY, 'original', CODES[1:])
    for bad in ({'recentUps': 21}, {'olderUps': True}, {'start': None}, {'through': DAY}):
        refs = {CODES[0]: {**fitted['references'][CODES[0]], **bad}}
        changed = {**fitted, 'references': refs, 'trainingId': window.digest(refs)}
        assert not opening_persistence.valid(changed, DAY, 'original', CODES)
    assert opening_persistence.adjustment(fitted, CODES[0]) == pytest.approx(.025 * (2 / 60 ** .5 + 4 / 20 ** .5))
    assert opening_persistence.adjustment(fitted, CODES[1]) == 0
    for sample in (rows[:-1], history(30, 12), history(31, 10)):
        assert opening_persistence.adjustment(opening_persistence.fit(sample, DAY, 'original'), CODES[0]) == 0
    extra = [(day, CODES[0], [], .01) for day in ('2026-09-01', DAY, '2026-12-22')]
    assert opening_persistence.fit(reversed(extra + rows), DAY, 'original') == fitted
    assert not opening_persistence.fit([('2026-05-01', CODES[0], [], .01)] + rows[1:], DAY, 'original')['references']
    with pytest.raises(ValueError, match='Duplicate'):
        opening_persistence.fit(rows + rows[:1], DAY, 'original')


def test_persistence_requires_multiple_days_full_pairs_and_no_loss_on_either_list():
    rows = []
    for day in range(1, 9):
        for i, code in enumerate(CODES):
            up = i < 3
            probabilities = dict.fromkeys(opening_direction.FIELDS, .49)
            probabilities['persistenceProbability'] = .6 if up else .49
            probabilities['reboundProbability'] = .6 if up else .49
            rows.append((f'2026-12-{day:02d}', code, .01 if up else 0., probabilities))

    def select():
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS,
                                        by_cutoff={'14:30': rows, '14:45': rows[18:]})

    rows[0][3]['reboundProbability'] = .49
    assert select()['field'] == 'reboundProbability'
    for i in (6, 12):
        rows[i][3]['reboundProbability'] = .49
    assert select()['field'] == 'persistenceProbability'
    assert select()['scores']['persistenceProbability']['withoutBestVsRebound'] == 2
    rows[-1][3]['persistenceProbability'] = .51
    assert select()['field'] == 'reboundProbability'
    del rows[0][3]['persistenceProbability']
    assert 'persistenceProbability' not in select()['scores']


def test_gap_cannot_be_promoted_by_one_day_or_filled_in_for_an_older_plan():
    rows = []
    for d in range(8):
        for i, code in enumerate(CODES):
            probabilities = dict.fromkeys(opening_direction.FIELDS, .49)
            probabilities['persistenceProbability'] = probabilities['gapProbability'] = .6 if i < 3 else .49
            rows.append((f'2026-12-{d+1:02d}', code, .01 if i < 3 else -.01, probabilities))

    def select():
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS, by_cutoff={'14:30': rows})

    rows[0][3]['persistenceProbability'] = .49
    assert select()['field'] == 'persistenceProbability'
    rows[6][3]['persistenceProbability'] = .49
    assert select()['field'] == 'gapProbability'
    assert select()['scores']['gapProbability']['withoutBestVsPersistence'] == 1
    del rows[-1][3]['gapProbability']
    assert 'gapProbability' not in select()['scores']


def test_flat_risk_uses_daily_rates_and_reverts_on_strong_or_short_history():
    sample = [(day, str(i), [], value) for day in range(20)
              for i, value in enumerate([0., -.01] if day % 2 else [.01, .01, -.01, -.02])]
    fitted = opening_flat.fit(sample, 'sample')
    assert fitted['upRate'] == fitted['flatRate'] == .25
    cohort = {'trainingId': 'sample', 'days': 20}
    assert opening_flat.valid(fitted, cohort)
    for bad in ({'flatRate': -.1}, {'flatRate': .8}, {'upRate': True}, {'cohortId': 'other'}, {'days': 19}):
        assert not opening_flat.valid({**fitted, **bad}, cohort)
    first = price(DAY, '09:35').model_copy(update={'open': 11., 'high': 11.01, 'low': 11.})
    assert opening_flat.predict(fitted, first, .54) == pytest.approx(.48)
    assert opening_flat.predict(fitted, price(DAY, '09:35'), .54) == .54
    for changed in ({'days': 19}, {'upRate': .51}):
        assert opening_flat.predict({**fitted, **changed}, first, .54) == .54
    for high in (11., 11.001):
        assert opening_flat.flat_risk(fitted, first.model_copy(update={'high': high})) is None


def test_flat_promotion_must_beat_reducing_the_same_number_of_weakest_calls_across_days():
    rows = []
    for d in range(8):
        for i, code in enumerate(CODES):
            up = i < 3
            p = dict.fromkeys(opening_direction.FIELDS, .49)
            p['gapProbability'] = .6 if up else .53
            p['flatAdjustedProbability'] = .6 if up else .48
            rows.append((f'2026-12-{d + 1:02d}', code, .01 if up else -.01, p))

    def select():
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS, by_cutoff={'14:45': rows})

    assert select()['field'] != 'flatAdjustedProbability'
    rows[3][3]['gapProbability'] = .62
    assert select()['field'] != 'flatAdjustedProbability'
    rows[9][3]['gapProbability'] = .62
    result = select()
    assert result['field'] == 'flatAdjustedProbability'
    assert result['scores']['flatAdjustedProbability']['sameCountCorrect'] == 44
    assert result['scores']['flatAdjustedProbability']['withoutBestVsSameCount'] == 2
    del rows[0][3]['flatAdjustedProbability']
    assert 'flatAdjustedProbability' not in select()['scores']


def test_flat_report_counts_missed_rises_and_breaks_same_count_ties_by_code():
    rows = [{'code': code, 'close': 11., 'actualMove': move, 'status': 'SETTLED', 'verified': True,
             'flatFallback': False, 'activityProbability': .49, 'gapProbability': .55,
             'flatAdjustedProbability': .55 if i == 3 else .5}
            for i, (code, move) in enumerate(zip(CODES, (0., -.02, .02, .01)))]
    batch = {'day': DAY, 'costBps': 20, 'rows': list(reversed(rows))}
    stats = review.by_stock([batch, batch], opening_direction.FLAT)[0]['comparison']
    assert stats['samples'] == 4 and stats['sameCountCorrect'] == 1
    assert stats['flat']['correct'] == 3 and stats['blockedFalseAlarms'] == 2
    assert stats['lostHits'] == stats['lostStrong'] == stats['blockedFlat'] == stats['blockedDrops'] == 1
    assert stats['withoutBestVsSameCount'] is None


def test_paired_rebound_audit_counts_recovered_rises_and_new_large_losses_once():
    rows = [{'code': code, 'close': 11., 'status': 'SETTLED', 'actualMove': move, 'verified': True,
             'reboundFallback': False, 'activityProbability': .51, 'fusedProbability': .5, 'reboundProbability': .51}
            for code, move in zip(CODES, (.01, -.01, .002, 0.))]
    window_rows = {'day': DAY, 'costBps': 20, 'rows': rows}
    group = review.by_stock([window_rows, window_rows], opening_direction.REBOUND)[0]
    assert group['duplicates'] == 4
    score = group['comparison']
    assert score['recoveredHits'] == score['addedFalseAlarms'] == 2
    assert score['recoveredStrong'] == score['addedDrops'] == 1


def test_dual_confirmation_combines_identical_exits_once_and_keeps_fees_separate():
    row = {'code': CODES[0], 'close': 11., 'status': 'SETTLED', 'actualMove': 0., 'verified': True,
           'fusedFallback': False, 'activityProbability': .51, 'confirmedProbability': .6, 'fusedProbability': .49}
    second = {**row, 'code': CODES[1], 'fusedFallback': True, 'fusedProbability': .6}
    third = {**row, 'code': CODES[2]}
    windows = [{'day': DAY, 'costBps': 20, 'rows': [row, {**second, 'status': 'MISSING_EXIT'}, third]},
               {'day': DAY, 'costBps': 20, 'rows': [row, second, {**third, 'actualMove': .03}]},
               {'day': DAY, 'costBps': 30, 'rows': [row]}]
    first, other = review.by_stock(windows, opening_direction.FUSED)
    assert first['duplicates'] == 1 and first['conflicts'] == 1
    assert first['comparison']['samples'] == 2 and first['comparison']['fallbacks'] == 1
    assert first['comparison']['blockedFalseAlarms'] == 1
    assert other['costBps'] == 30 and other['comparison']['samples'] == 1


def test_shape_score_is_sealed_as_a_ranking_only_and_uses_no_future_prices(mixed_opening):
    auto, now, _ = mixed_opening
    with auto.service.store.connect() as db:
        db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.amount',
                   1000000. * CAST(substr(ended_at,9,2) AS INTEGER) + 1.e7)
                   WHERE substr(ended_at,12,5)='09:35'""")
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    activity = plan['activityModel']
    score = opening_shape.SCORE
    quote = auto.store.get(window.quote_key(DAY, CODES[0]))
    assert score in quote and score not in opening_direction.FIELDS
    field = opening_resolution.FIELD
    assert field in quote and field not in opening_direction.FIELDS
    assert field not in opening_direction.available_fields(plan['cohortModel'], activity, plan['model'])
    assert quote['probability'] == quote[opening_direction.BASE]
    assert window.verified_quote(plan, CODES[0], quote, END)
    stripped = {k: v for k, v in quote.items() if k not in ('fingerprint', score)}
    assert not window.verified_quote(plan, CODES[0], window.seal(stripped), END)
    assert not window.verified_quote(plan, CODES[0], window.seal({**stripped, score: quote[score] + .1}), END)
    unsigned = {k: v for k, v in plan.items() if k != 'fingerprint'}
    edited = {**activity, 'shape': {**activity['shape'], 'referenceId': 'changed'}}
    assert not window.valid_plan(window.seal({**unsigned, 'activityModel': edited}), DAY, END)
    broken = {**activity, 'typical': {**activity['typical'], 'references': None}}
    assert not window.valid_plan(window.seal({**unsigned, 'activityModel': broken}), DAY, END)
    calibration = activity['shape']['resolution']
    damaged = {**calibration, 'strength': .07}
    edited = {**activity, 'shape': {**activity['shape'], 'resolution': damaged}}
    assert not window.valid_plan(window.seal({**unsigned, 'activityModel': edited}), DAY, END)
    previous = {**activity, 'shape': {k: v for k, v in activity['shape'].items() if k != 'resolution'}}
    ranking = window.seal({**unsigned, 'activityModel': previous})
    assert window.valid_plan(ranking, DAY, END)
    excluded = ('fingerprint', field, opening_flat_history.FIELD, opening_activity_shift.FIELD, opening_liquidity.SCORE)
    only_score = {k: v for k, v in quote.items() if k not in excluded}
    assert not window.verified_quote(plan, CODES[0], window.seal(only_score), END)
    assert window.verified_quote(ranking, CODES[0], window.seal({**only_score, 'planId': ranking['fingerprint']}), END)
    old = window.seal({**unsigned, 'activityModel': {k: v for k, v in activity.items() if k != 'shape'}})
    assert window.valid_plan(old, DAY, END)
    assert not window.verified_quote(old, CODES[0], window.seal({**stripped, 'planId': old['fingerprint']}), END)
    stripped.pop(field)
    stripped.pop(opening_flat_history.FIELD)
    stripped.pop(opening_activity_shift.FIELD)
    stripped.pop(opening_liquidity.SCORE)
    assert window.verified_quote(old, CODES[0], window.seal({**stripped, 'planId': old['fingerprint']}), END)
    with auto.service.store.connect() as db:
        now[0] += timedelta(seconds=1)
        early = review.report(db, now[0], count=1)
        assert not early['shapeByStock'] and all('shapeRanking' not in g for g in early['groups'])
        assert all('flatHistoryQuota' not in w for g in early['groups'] for w in g['windows'])
        assert all(field in r for g in early['groups'] for w in g['windows'] for r in w['rows']
                   if r['status'] != 'NO_QUOTE')
        assert all(g['accuracy']['resolutionComparison']['samples'] == 0 for g in early['groups'])
        before = window.prepare(db, DAY)['activityModel']['shape']
        db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                   (CODES[0], DAY + 'T10:00:00', price(DAY, '10:00', 13.).model_dump_json()))
        assert window.prepare(db, DAY)['activityModel']['shape'] == before


def test_flat_history_is_frozen_before_quotes_and_cannot_enter_primary_selection(mixed_opening):
    auto, now, _ = mixed_opening
    code = CODES[0]
    with auto.service.store.connect() as db:
        db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.amount',
                   1000000. * CAST(substr(ended_at,9,2) AS INTEGER) + 1.e7)
                   WHERE substr(ended_at,12,5)='09:35'""")
        db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.close',10.975)
                   WHERE code=? AND substr(ended_at,12,5)='10:00'""", (code,))
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    quote = auto.store.get(window.quote_key(DAY, code))
    activity = plan['activityModel']
    resolution = activity['shape']['resolution']
    field = opening_flat_history.FIELD
    assert field not in opening_direction.FIELDS
    assert field not in opening_direction.available_fields(plan['cohortModel'], activity, plan['model'])
    assert resolution['flatHistory']['references'][code] == 'F' * 20
    assert quote[field] < quote[opening_resolution.FIELD]
    assert quote['probability'] == quote[opening_direction.BASE]
    assert window.verified_quote(plan, code, quote, END)
    payload = {k: v for k, v in quote.items() if k not in ('fingerprint', field)}
    assert not window.verified_quote(plan, code, window.seal(payload), END)
    assert not window.verified_quote(plan, code, window.seal({**payload, field: .99}), END)
    unsigned = {k: v for k, v in plan.items() if k != 'fingerprint'}
    calibration = {k: v for k, v in resolution.items()
                   if k not in ('flatHistory', 'activityShiftVersion', 'activityQuotaVersion')}
    old_activity = {**activity, 'shape': {**activity['shape'], 'resolution': calibration}}
    old = window.seal({**unsigned, 'activityModel': old_activity})
    assert window.valid_plan(old, DAY, END)
    legacy = {**payload, 'planId': old['fingerprint']}
    assert not window.verified_quote(old, code, window.seal(legacy), END)
    legacy.pop(opening_activity_shift.FIELD)
    legacy.pop(opening_liquidity.SCORE)
    assert window.verified_quote(old, code, window.seal(legacy), END)
    assert not window.verified_quote(old, code, window.seal({**legacy, field: quote[field]}), END)
    invalid = {**resolution, 'flatHistory': {**resolution['flatHistory'], 'sessions': [DAY]}}
    altered = {**activity, 'shape': {**activity['shape'], 'resolution': invalid}}
    assert not window.valid_plan(window.seal({**unsigned, 'activityModel': altered}), DAY, END)
    selection = {**plan['directionSelection'], 'field': field}
    assert not window.valid_plan(window.seal({**unsigned, 'directionSelection': selection}), DAY, END)

    now[0] = opening_marks.bounds(DAY)[0]
    auto.opening.freeze_marks(now[0], {code: MinuteBatch([price(DAY, '10:00', 11.)], 'SINA_5M_RAW', [])})
    with auto.service.store.connect() as db:
        db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.close',11.03)
                   WHERE code=? AND substr(ended_at,12,5)='10:00'""", (code,))
        for group in plan['groups'].values():
            candidate = next(r for r in group['rows'] if r['code'] == code)
            outcome(db, candidate['reportId'], DAY + 'T10:01:00', .01)
        report = review.report(db, START.replace(hour=11), count=1)
    paired, = report['flatHistoryByStock']
    assert paired['duplicates'] == 1 and paired['comparison']['samples'] == 1
    assert paired['comparison']['previousField'] == opening_resolution.FIELD
    score = report['priceDirection']['scores'][field]
    assert score['samples'] == score['correct'] == 1 and score['up'] == 0
    for group in report['groups']:
        assert group['windows'][0]['priceCheck']['scores'][field] == score
        quota = group['windows'][0]['flatHistoryQuota']
        assert quota['status'] == 'READY' and quota['quotes'] == group['windows'][0]['quotes']
        assert quota['slots'] == sum(r.get(opening_resolution.FIELD, 0) > .5 for r in group['windows'][0]['rows'])
        row = next(r for r in group['windows'][0]['rows'] if r['code'] == code)
        assert row[field] == quote[field] and row['flatHistorySamples'] == row['flatHistoryFlats'] == 20
        assert not row['flatHistoryFallback']
        assert group['accuracy']['flatHistoryComparison']['samples'] == 1


def test_move_blend_is_sealed_and_never_added_to_legacy_quotes(mixed_opening):
    auto, _, _ = mixed_opening
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    original = auto.store.get(window.quote_key(DAY, CODES[0]))
    assert model.BLEND in original and original['probability'] == original['baseProbability']
    assert window.verified_quote(plan, CODES[0], original, END)
    changed = {k: v for k, v in original.items() if k != 'fingerprint'}
    assert not window.verified_quote(plan, CODES[0], window.seal({**changed, model.BLEND: 0.}), END)
    old = {k: v for k, v in plan.items() if k != 'fingerprint'}
    fit = {k: v for k, v in plan['model'].items() if k != 'moveBlendVersion'}
    legacy = window.seal({**old, 'model': fit})
    assert window.valid_plan(legacy, DAY, END)
    del changed[model.BLEND]
    changed['planId'] = legacy['fingerprint']
    assert window.verified_quote(legacy, CODES[0], window.seal(changed), END)
    wrong = window.seal({**old, 'model': {**fit, 'moveBlendVersion': 'wrong'}})
    assert not window.valid_plan(wrong, DAY, END)


def test_move_blend_keeps_stock_differences_when_base_slope_is_zero(opening):
    auto, _, _ = opening
    auto.tick()
    fit = auto.store.get(window.plan_key(DAY))['model']
    bar = price(DAY, '09:35')
    constant = {**fit, 'probabilityFit': [0., -.01]}
    up = model.predict({**constant, 'returnFit': [0., .02]}, bar)
    down = model.predict({**constant, 'returnFit': [0., -.02]}, bar)
    assert up['probability'] == down['probability'] == .49
    assert down[model.BLEND] < .49 < .5 < up[model.BLEND]
    assert model.blend_probability(.5, 0., .001) == .5
    assert model.blend_probability(.5, .001, 0.) == model.blend_probability(.5, .01, .01)
    assert model.blend_probability(.5, 1., .001) == .75
    rows = [{'probability': .49, 'cohortProbability': .4 + i / 20} for i in range(6)]
    opening_direction.rank(rows, level_only=True)
    assert not any('baseRank' in r for r in rows)
    assert rows[-1]['cohortRank'] == 1


def test_move_blend_needs_both_lists_and_beats_same_count_without_backfilling_old_days():
    rows = []
    for d in range(8):
        for i, code in enumerate(CODES):
            probabilities = dict.fromkeys(opening_direction.FIELDS, .49)
            probabilities[model.BLEND] = .6 if i >= 3 else .4
            rows.append((f'2026-12-{d+1:02d}', code, .01 if i >= 3 else 0., probabilities))

    def select(cutoffs):
        return opening_direction.select(rows, DAY, fields=opening_direction.FIELDS,
                                        by_cutoff={cutoff: rows for cutoff in cutoffs})

    assert select(['14:30'])['field'] == opening_direction.BASE
    chosen = select(['14:30', '14:45'])
    assert chosen['field'] == model.BLEND
    assert chosen['scores'][model.BLEND]['extraHits'] == 24
    assert chosen['scores'][model.BLEND]['withoutBestVsSameCount'] == 42
    for _, _, move, p in rows:
        p[opening_direction.BASE] = .499 if move > 0 else .49
    assert select(['14:30', '14:45'])['field'] == opening_direction.BASE
    del rows[0][3][model.BLEND]
    assert model.BLEND not in select(['14:30', '14:45'])['scores']


def test_paired_accuracy_keeps_fallbacks_and_separates_missing_and_unverified():
    def row(old, new, move, verified=True, fallback=False):
        return {'cohortProbability': old, 'activityProbability': new, 'actualMove': move, 'verified': verified,
                'activityFallback': fallback, 'status': 'SETTLED' if move is not None else 'PENDING'}

    result = review.accuracy([{'rows': [row(.5, .51, .01), row(.8, .5, 0., False), row(.8, .2, None)]},
                              {'rows': [row(.6, .6, -.02, fallback=True), {'status': 'NO_QUOTE'}]}])
    assert (result['quotes'], result['samples'], result['verified'], result['fallbacks']) == (4, 3, 2, 1)
    assert result['previous']['correct'] == 0 and result['activity']['correct'] == 2
    assert result['activity']['dailyAccuracy'] == .5 and result['gainWithoutBest'] == 0
    assert result['activity']['verifiedCorrect'] == 1 and result['activity']['falseAlarms'] == 1
    assert 'typicalComparison' not in result
    mixed = review.accuracy([{'rows': [row(.8, .4, .01), {**row(.4, .7, -.01), 'typicalProbability': .4,
                                                           'typicalFallback': True}]}])
    paired = mixed['typicalComparison']
    assert mixed['samples'] == 2 and paired['samples'] == paired['fallbacks'] == 1
    assert paired['previous']['correct'] == paired['typical']['correct'] == 1 and paired['activity']['correct'] == 0
