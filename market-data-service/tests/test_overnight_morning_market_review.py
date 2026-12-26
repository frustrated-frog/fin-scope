from copy import deepcopy
from datetime import timedelta
import json

import pytest

from finscope_market_data.overnight import morning_market_review as review, morning_pool
from finscope_market_data.overnight import tail_selection_review, v2_evaluation
from test_overnight_automation import flow
from test_overnight_morning_market_forward import NEXT, SIGNAL, capture, prepare, record
from test_overnight_morning_price_marks import tape

DUE = NEXT.replace(hour=10, minute=0, second=20)


def saved(auto, tmp_path, monkeypatch, *, fallback=False):
    entries = prepare(auto, tmp_path, monkeypatch)
    if fallback:
        (tmp_path / '20261009.zip').unlink()
    current = entries['14:45']
    current['study']['morningMarket'] = capture(auto, entries)
    record(auto, current)
    with auto.service.store.connect() as db:
        archived = v2_evaluation.frozen(db, DUE)
    for cut, entry in entries.items():
        entry['study'] = archived[SIGNAL, cut]
    return list(entries.values())


def test_only_first_observed_prices_count_and_do_not_change_trade_results(flow, tmp_path, monkeypatch):
    auto, now, calls, _ = flow
    entries = saved(auto, tmp_path, monkeypatch)
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'2': tape(10.1, day=str(DUE.date())), '1': tape(10., day=str(DUE.date()))})
    with auto.service.store.connect() as db:
        (pending,) = morning_pool.review(entries, db=db, through=DUE)
        before = review.review(db, entries, pending)
        assert before['summary']['price'] is None and before['history'][0]['price']['baseBrier'] is None
        (pool,) = morning_pool.review(entries, db=db, through=DUE + timedelta(seconds=1))
        original = deepcopy(pool)
        result = review.review(db, entries[::-1], pool)
    assert not calls and pool == original
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert not result['eligible'] and result['forecasts'] == 6 and result['applied'] == 1
    assert result['summary']['trade'] == before['summary']['trade']
    assert result['summary']['verifiedPrice'] is None
    summary = result['summary']['price']
    assert summary['samples'] == 2 and summary['up'] == 1
    assert summary['baseCorrect'] == 1 and summary['trialCorrect'] == 2
    assert summary['gain'] == summary['hitGain'] == summary['worst'] == 1 and summary['falseCallGain'] == 0
    assert summary['brierChange'] < 0 and summary['gainBlockInterval95'] is None
    assert result['summary']['vsPool']['gain'] == 1
    assert result['sourceGroups'] == {
        'consistent': dict(days=1, pricedDays=1, forecasts=6, samples=2, changedDays=1, changedCalls=1,
                           unpricedChanges=0, baseCorrect=1, trialCorrect=2, gain=1, hitGain=1, falseCallGain=0)}
    changed, = result['history'][0]['changes']
    assert changed['code'] == '2' and changed['cutoff'] == '14:30'
    assert changed['price'] is True and changed['trade'] is False


def test_missing_changed_price_keeps_the_call_and_reduces_worst_case(flow, tmp_path, monkeypatch):
    auto, now, *_ = flow
    entries = saved(auto, tmp_path, monkeypatch)
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'0': tape(day=str(DUE.date()))})
    with auto.service.store.connect() as db:
        pool, = morning_pool.review(entries, db=db, through=DUE + timedelta(seconds=1))
        result = review.review(db, entries, pool)
    mark = result['summary']['price']
    assert mark['forecasts'] == 6 and mark['samples'] == 1 and mark['missingAdded'] == 1
    assert mark['worst'] == -1 and mark['gain'] == 0
    assert result['history'][0]['changes'][0]['price'] is None
    assert result['sourceGroups']['consistent']['unpricedChanges'] == 1


def test_price_changes_wait_for_the_morning_collection_window(flow, tmp_path, monkeypatch):
    auto, now, *_ = flow
    entries = saved(auto, tmp_path, monkeypatch)
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'0': tape(day=str(DUE.date()))})
    end = DUE.replace(hour=11, minute=30, second=0)
    with auto.service.store.connect() as db:
        for stamp, state in [(DUE - timedelta(hours=1), 'NOT_DUE'), (DUE, 'NOT_DUE'),
                             (DUE + timedelta(seconds=1), 'COLLECTING'),
                             (end - timedelta(microseconds=1), 'COLLECTING'), (end, 'NO_MARK')]:
            pool, = morning_pool.review(entries, db=db, through=stamp)
            result = review.review(db, entries, pool, through=stamp)
            day, = result['history']
            change, = day['changes']
            assert change['priceStatus'] == state and change['price'] is None
            assert result['sourceGroups']['consistent'].get('pendingChanges', 0) == int(state != 'NO_MARK')
            if state == 'NOT_DUE':
                assert result['summary']['price'] is None
            else:
                assert result['summary']['price']['samples'] == 1
                assert result['summary']['price']['worst'] == -1


def test_reused_or_out_of_window_price_pool_cannot_settle_earlier_reviews(flow, tmp_path, monkeypatch):
    auto, now, *_ = flow
    entries = saved(auto, tmp_path, monkeypatch)
    now[0] = DUE + timedelta(minutes=1)
    auto.opening.freeze_marks(now[0], {'2': tape(day=str(DUE.date()))})
    with auto.service.store.connect() as db:
        through = now[0] + timedelta(seconds=1)
        pool, = morning_pool.review(entries, db=db, through=through)
        assert review.review(db, entries, pool, through=through)['invalid'] == 0
        assert review.review(db, entries, pool, through=now[0])['invalid'] == 1
        mark, = [r for r in pool['priceCheck']['rows'] if r['status'] == 'PRICED']
        for timestamp in [DUE - timedelta(seconds=1), DUE.replace(hour=11, minute=30, second=0)]:
            mark['frozenAt'] = timestamp.isoformat()
            invalid = review.review(db, entries, pool, through=DUE + timedelta(hours=2))
            assert invalid['invalid'] == 1 and not invalid['history']


def test_fallback_counts_in_the_comparison_and_never_reuses_other_costs(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = saved(auto, tmp_path, monkeypatch, fallback=True)
    pool, = morning_pool.review(entries)
    with auto.service.store.connect() as db:
        result = review.review(db, entries, pool)
        assert review.review(db, entries, dict(costBps=10)) is None
    assert result['missingContext'] == 1 and result['applied'] == 0
    assert result['sourceGroups'] == {}
    assert not result['history'][0]['changes'] and result['history'][0]['gaps'] == ['2026-10-09|DAILY']
    assert result['summary']['trade']['samples'] == 6 and result['summary']['trade']['gain'] == 0


@pytest.mark.parametrize('only_today,expected', [(False, 'consistent'), (True, 'mixed')])
def test_source_changes_are_measured_within_slot_and_survive_a_revised_feed(
        flow, tmp_path, monkeypatch, only_today, expected):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    pattern = (SIGNAL if only_today else '%') + '|SCAN|14:45'
    with auto.service.store.connect() as db:
        changed = db.execute("""UPDATE overnight_automation_job
            SET payload=json_set(payload,'$.sourceCode','TENCENT_LIVE') WHERE key LIKE ?""", (pattern,))
        assert changed.rowcount == (1 if only_today else 6)
        db.commit()
    entries['14:45']['study']['morningMarket'] = capture(auto, entries)
    daily = list(entries.values())
    pool, = morning_pool.review(daily)
    with auto.service.store.connect() as db:
        db.execute("DELETE FROM overnight_automation_job WHERE key LIKE '%|SCAN|%'")
        result = review.review(db, daily, pool)
    assert result['invalid'] == 0 and result['applied'] == 1
    day, = result['history']
    assert day['mixedCutoffs'] == (['14:45'] if only_today else [])
    assert day['scanSources'] == {'14:30': 'EASTMONEY_LIVE', '14:45': 'TENCENT_LIVE'}
    assert set(result['sourceGroups']) == {expected}
    counts = result['sourceGroups'][expected]
    assert counts['samples'] == counts['pricedDays'] == 0
    assert counts['changedCalls'] == counts['unpricedChanges'] == 1
    assert result['summary']['price'] is None


def test_source_groups_keep_the_full_denominator_and_only_applied_days():
    sample = dict(base=.4, price=False, market=.6)
    unchanged = dict(sample, market=.4)
    history = []
    for status, cuts, quotes in (
            ('APPLIED', [], [sample, unchanged]),
            ('APPLIED', [], [unchanged]),
            ('APPLIED', ['14:30'], [dict(sample, price=None)]),
            ('COUNT_LIMIT', [], [unchanged]),
            ('MISSING_CONTEXT', ['14:30'], [unchanged])):
        history.append(dict(status=status, forecasts=len(quotes), mixedCutoffs=cuts,
                            changes=[q for q in quotes if q['market'] > .5],
                            price=review.metrics.daily(quotes, 'price', 'base', 'market')))
    groups = review._source_groups(history)
    assert groups['consistent']['days'] == 2 and groups['consistent']['changedDays'] == 1
    assert groups['consistent']['samples'] == 3 and groups['consistent']['falseCallGain'] == 1
    assert groups['mixed']['days'] == 1 and groups['mixed']['unpricedChanges'] == 1
    assert review._summary(history, 'price')['samples'] == 5


def test_reject_duplicate_partial_mismatched_or_modified_data(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = saved(auto, tmp_path, monkeypatch)
    pool, = morning_pool.review(entries)
    row = dict(day=SIGNAL, code='2', cutoff='14:30', base=.47, trial=.49, up=True,
               status='PRICED', verified=True)
    with auto.service.store.connect() as db:
        def check(batch, marks):
            return review.review(db, batch, {**pool, 'priceCheck': dict(rows=marks)})

        assert check(entries, [row])['summary']['verifiedPrice']['samples'] == 1
        assert check(entries, [row, row])['invalid'] == 1
        assert check(entries, [{**row, 'base': .6}])['invalid'] == 1
        assert check(entries, [{**row, 'up': 1}])['invalid'] == 1
        assert check(entries[:1], []) is None
        assert check(entries[1:], [])['invalid'] == 1
        assert check(entries + entries[:1], [])['invalid'] == 1
        entries[0]['selectionReview']['morningId'] = 'another'
        assert check(entries, [])['invalid'] == 1
        entries[1]['study'].pop('morningMarket')
        entries[1]['study']['morningMarketError'] = 'INVALID_WINDOW'
        bad = check(entries, [])
        assert bad['invalid'] == 1 and bad['forecasts'] == 0 and bad['summary']['price'] is None


def test_comparison_is_exposed_only_on_forward_reviews(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = saved(auto, tmp_path, monkeypatch)
    original = morning_pool.review(entries)
    monkeypatch.setattr(morning_pool, 'review', lambda *args, **kwargs: deepcopy(original))
    data = [{k: v for k, v in entry.items() if k != 'selectionReview'} for entry in entries]

    def check_clock(db, daily, pool, *, through):
        assert through == DUE
        return dict(eligible=False, invalid=0)

    monkeypatch.setattr(review, 'review', check_clock)
    with auto.service.store.connect() as db:
        live, _ = tail_selection_review.summarize(db, data, DUE, False)
        past, _ = tail_selection_review.summarize(db, data, DUE, True)
    assert live['morningPoolByStock'][0]['marketShift'] == dict(eligible=False, invalid=0)
    assert 'morningPoolByStock' not in past


def test_daily_weights_and_intervals_use_distinct_settlement_dates():
    history = []
    for i in range(20):
        quotes = [dict(price=True, base=.4, market=.6)] * (30 if i else 1)
        history.append(dict(price=review.metrics.daily(quotes, 'price', 'base', 'market')))
    assert review._summary(history[:19], 'price')['gainBlockInterval95'] is None
    result = review._summary(history, 'price')
    assert result['days'] == 20 and result['samples'] == 571
    assert result['gainBlockInterval95'] == [1., 1.]
    assert result['brierChange'] == pytest.approx(-.2)
