from math import log1p

import pytest

from finscope_market_data.overnight import opening_shape as shape
from finscope_market_data.overnight.models import MinuteBar


def observations():
    return [{'code': str(i), 'probability': .47, 'close': 10., 'shapeScore': float(i),
             'typicalProbability': .1 * (8 - i), 'cohortProbability': .1 * (i + 1),
             'status': 'SETTLED', 'verified': True, 'actualMove': .01 if i >= 6 else 0.} for i in range(8)]


def test_shorter_wick_normalized_median_and_amount_are_dimensionless():
    ref = shape.reference([None, .02, 1.e7], [2.e7, .005])
    assert ref == [2.e7, .25]
    assert shape.features([.01, .01, .04, .25, log1p(2.e7)], ref) == pytest.approx([.25, 0., .25])
    assert shape.features([-.01, .01, .04, -.25, log1p(2.e7)], ref) == pytest.approx([.25, 0., .25])
    assert shape.features([.01, .01, .04, .5, log1p(2.e7)], ref)[0] == 0
    model = {'references': {'a': ref}, 'center': [.25, 0., .25], 'spread': [.1, 1., .1]}
    bar = MinuteBar(ended_at='2026-12-25T09:35', open=10., high=10.2, low=9.8, close=10.1, amount=2.e7)
    assert shape.score(model, 'a', bar) == pytest.approx(0.)
    assert shape.score(model, 'b', bar) is None
    assert shape.score(model, 'a', bar.model_copy(update={'amount': 4.e7})) < 0
    assert shape.score(model, 'a', bar.model_copy(update={'close': 10.2}), [980, 1020]) == -4.


def test_exact_matched_quarter_is_set_before_settlement_no_refill_and_no_tie_break_by_label():
    rows = observations()
    rows[-1]['status'] = 'PENDING'
    shape.rank(rows)
    assert rows[-1]['shapeRank'] == 1 and rows[-2]['shapeRank'] == 2
    assert 'shapeRank' not in rows[-3]
    result = shape.compare([{'rows': rows}])
    assert result['paired'] == result['quotes'] == 8
    assert result['shape']['selected'] == result['typical']['selected'] == 2
    assert result['shape']['settled'] == result['shape']['up'] == 1
    rows[-1]['status'] = 'SETTLED'
    rows[-1]['actualMove'] = -.01
    shape.rank(rows)
    assert rows[-1]['shapeRank'] == 1
    rows[-3]['shapeScore'] = rows[-2]['shapeScore']
    shape.rank(rows)
    assert shape.compare([{'rows': rows}]) is None
    assert not any(key in r for r in rows for _, key in shape.RANKS)
    rows = observations()
    for r in rows[:3]:
        del r['shapeScore']
    shape.rank(rows)
    assert not any('shapeRank' in r for r in rows)


def test_pooled_rank_deduplicates_both_lists_before_quota_and_excludes_conflicting_results():
    rows = observations()
    first = {'day': '2026-12-25', 'costBps': 20, 'rankingClosed': True, 'rows': rows[:7]}
    second = {**first, 'rows': [dict(r) for r in rows[1:]]}
    first['rows'][-1]['status'] = 'MISSING_EXIT'
    assert not shape.by_stock([{**first, 'rankingClosed': False}])
    pooled, = shape.by_stock([first, second])
    assert pooled['duplicates'] == 6 and pooled['comparison']['shape']['up'] == 2
    assert pooled['comparison']['shape']['selected'] == 2
    assert all('shapeRank' not in r for r in rows)
    first['rows'][-1].update(status='SETTLED', actualMove=-.03)
    pooled, = shape.by_stock([first, second])
    assert pooled['conflicts'] == 1 and pooled['comparison']['shape']['settled'] == 1
    assert pooled['comparison']['shape']['selected'] == 2
    assert len(shape.by_stock([first, {**second, 'costBps': 30}])) == 2
