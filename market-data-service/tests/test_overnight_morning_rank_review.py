from copy import deepcopy
from datetime import timedelta
import json

from finscope_market_data.overnight import morning_pool, morning_price_marks, morning_rank_review as review
from test_overnight_automation import flow
from test_overnight_morning_rank_forward import LATE, SIGNAL, rank, setup


def data(auto, monkeypatch):
    early, late, _ = setup(auto, monkeypatch)
    value = rank.capture(auto.service.store, LATE, late['study'], lambda: LATE + timedelta(seconds=30))
    late['study']['morningRank'] = value
    # 0 and 1 leave the quota. The 14:45 outcome for 1 is unavailable. 4 and 5 join.
    late['selectionReview']['calibration'][1]['actual'] = None
    late['selectionReview']['calibration'][4]['actual'] = .02
    early['selectionReview']['calibration'][5]['actual'] = .01
    items = [early, late]
    pool = morning_pool.review(items)[0]
    marks = []
    for i in range(6):
        cut = '14:45' if i < 5 else '14:30'
        study = items[int(i < 5)]['study']
        marks.append(dict(day=SIGNAL, cutoff=cut, code=str(i), status='PRICED', verified=i != 4, up=i in (1, 4),
                          base=study['morningMove']['rows'][i]['probability'],
                          trial=study['morningPool']['rows'][i]['probability']))
    pool['priceCheck'] = {'rows': marks}
    return items, pool


def test_match_identical_frozen_names_for_trades_prices_and_verified_prices(flow, monkeypatch):
    items, pool = data(flow[0], monkeypatch)
    original = deepcopy(pool)
    result = review.review(items, pool)
    assert json.loads(json.dumps(result, allow_nan=False)) == result and pool == original
    assert result['forecasts'] == 6 and result['slots'] == 2 and result['replaced'] == 2 and result['invalid'] == 0
    d = result['history'][0]
    assert [r['code'] for r in d['changes']] == ['0', '1', '4', '5']
    assert d['changes'][1]['trade'] is None and d['changes'][1]['price'] is True
    assert d['changes'][-1]['cutoff'] == '14:30'
    assert d['trainingDays'] == 91 and d['trainedThrough'] == '2026-06-05'
    t = result['summary']['trade']
    assert t['days'] == 1 and t['samples'] == 5 and t['up'] == 3
    assert t['pooled'] == {'correct': 3, 'hits': 1, 'errors': 0}
    assert t['ranked'] == {'correct': 4, 'hits': 2, 'errors': 0}
    assert t['removedMissing'] == 1 and t['addedMissing'] == 0 and (t['hitLower'], t['hitUpper']) == (0, 1)
    assert 'gainBlockInterval95' not in t
    p = result['summary']['price']
    assert p['samples'] == 6 and p['up'] == 2 and p['ranked']['hits'] == p['pooled']['hits'] == 1
    verified = result['summary']['verifiedPrice']
    assert verified['samples'] == 5 and verified['ranked']['hits'] == 0
    assert (verified['hitLower'], verified['hitUpper']) == (-1, 0)
    pool.pop('priceCheck')
    no_marks = review.review(items, pool)['summary']
    assert no_marks['price']['samples'] == 0 and no_marks['trade'] == t


def test_reject_partial_duplicate_conflicting_or_different_cost_evidence(flow, monkeypatch):
    items, pool = data(flow[0], monkeypatch)
    assert review.review(items, {**pool, 'costBps': 40}) is None
    assert review.review(items[:1], pool) is None
    for batch in (items[1:], [*items, items[0]]):
        invalid = review.review(batch, pool)
        assert invalid['invalid'] == 1 and not invalid['history']
    revised = deepcopy(items)
    revised[0]['selectionReview']['morningId'] = 'unrelated'
    assert review.review(revised, pool)['invalid'] == 1
    wrong = deepcopy(pool)
    wrong['priceCheck']['rows'][0]['base'] = .123
    assert review.review(items, wrong)['invalid'] == 1
    revised = deepcopy(items)
    revised[1]['study']['morningRank']['selected'].pop()
    assert review.review(revised, pool)['invalid'] == 1
    items[1]['study'].pop('morningRank')
    assert review.review(items, pool) is None
    items[1]['study']['morningRankError'] = 'INVALID_WINDOW'
    assert review.review(items, pool)['invalid'] == 1


def test_reject_duplicate_codes_across_price_rows_and_inconsistent_prices(flow, monkeypatch):
    items, pool = data(flow[0], monkeypatch)
    rows = pool['priceCheck']['rows']
    for duplicate in [dict(rows[0]), dict(rows[0], up=True), dict(rows[0], cutoff='14:30')]:
        invalid = review.review(items, {**pool, 'priceCheck': {'rows': [*rows, duplicate]}})
        assert invalid['invalid'] == 1 and not invalid['history']
    for patch in [dict(up=None), dict(up=1), dict(status='NO_MARK'), dict(open=9., end=10.),
                  dict(cutoff='14:30'), dict(targetDay=SIGNAL)]:
        invalid = review.review(items, {**pool, 'priceCheck': {'rows': [{**rows[0], **patch}, *rows[1:]]}})
        assert invalid['invalid'] == 1 and not invalid['history']
    assert review.review(items, pool)['invalid'] == 0


def test_pending_rank_changes_keep_the_quota_and_never_count_as_prices(flow, monkeypatch):
    items, pool = data(flow[0], monkeypatch)
    pool.pop('priceCheck')
    items[1]['study']['morningPriceVersion'] = morning_price_marks.VERSION
    result = review.review(items, pool, through=LATE + timedelta(hours=1))
    day, = result['history']
    assert [r['priceStatus'] for r in day['changes']] == ['NOT_DUE'] * 3 + ['NOT_TRACKED']
    assert all(r['price'] is None for r in day['changes'])
    score = result['summary']['price']
    assert score['samples'] == 0 and (score['hitLower'], score['hitUpper']) == (-2, 2)
    assert morning_price_marks.comparison_status('2099-01-05', None, True, {}, {}) == 'UNKNOWN_SESSION'


def test_cross_date_intervals_resample_the_change_in_correct_predictions():
    counts = review._counts([dict(base=False, pooled=False, ranked=True, price=True),
                             dict(base=True, pooled=True, ranked=False, price=False)], 'price')
    summary = review._summary([{'price': counts}] * 20, 'price')
    assert summary['days'] == 20 and summary['gainBlockInterval95'] == [1., 1.]
