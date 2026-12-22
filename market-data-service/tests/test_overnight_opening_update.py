from collections import Counter
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_direction, opening_extremes, opening_update as model
from finscope_market_data.overnight import opening_review as review, opening_window as window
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


def test_direction_is_frozen_reverified_and_legacy_quotes_stay_unpaired(opening):
    auto, now, _ = opening
    with auto.service.store.connect() as db:
        db.execute("UPDATE overnight_outcome SET payload=json_set(payload,'$.targets[0].actualNetReturn',0.2)"
                   " WHERE prediction_id LIKE ?", ('%' + CODES[0],))
    auto.tick()
    plan = auto.store.get(window.plan_key(DAY))
    quote = auto.store.get(window.quote_key(DAY, CODES[0]))
    assert 0 < quote['cohortProbability'] < 1 and window.verified_quote(plan, CODES[0], quote, END)
    changed = {k: v for k, v in quote.items() if k != 'fingerprint'}
    assert not window.verified_quote(plan, CODES[0], window.seal({**changed, 'cohortProbability': 0.}), END)
    del changed['cohortProbability']
    assert not window.verified_quote(plan, CODES[0], window.seal(changed), END)
    legacy = window.seal({k: v for k, v in plan.items() if k not in ('cohortModel', 'fingerprint')})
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
