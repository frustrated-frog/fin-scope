from math import exp, log, sqrt

import pytest

from finscope_market_data.overnight import opening_liquidity as order
from finscope_market_data.overnight.models import MinuteBar


def quote(**overrides):
    bar = dict(ended_at='2026-12-25T09:35', open=10., high=10.4, low=9.6, close=10.2, amount=25_000_000.)
    return MinuteBar(**{**bar, **overrides})


def test_score_blends_first_bar_and_price_grid_with_sqrt_turnover():
    first = quote()
    actual = order.score(.48, first, .8, (None, .04, 12_500_000.), 10., None)
    surprise = (.15 - log(2) ** 2 + .5 - log(2)) / 2
    flat = 1 / (1 + 2 * sqrt(80 * 40.8))
    activity = (1 - flat) / (1 + exp(-.1 * (surprise + .4 - .5 * .5)))
    assert actual == pytest.approx((.48 + activity) / 2)
    # A high-turnover bar is fully weighted. Negative gaps never create a rebound bonus.
    big = quote(amount=200_000_000.)
    result = order.score(.45, big, 1.5, (None, .08, 200_000_000.), 11., None)
    assert result == order.score(.45, big, 1., (None, .08, 200_000_000.), 10.2, None)
    assert result == pytest.approx((1 - 1 / (1 + 2 * sqrt(80 * 81.6))) / (1 + exp(-.0825)))


@pytest.mark.parametrize('score, ref, close', [
    (None, [None, .01, 10.], 10.), (0., [], 10.), (0., [None, 0., 10.], 10.),
    (0., [None, .01, 10.], None), (0., [None, .01, float('inf')], 10.)
])
def test_incomplete_references_preserve_previous_order_score(score, ref, close):
    assert order.score(.54, quote(), score, ref, close, None) == .54


def test_off_grid_and_limit_quotes_keep_their_previous_score():
    for bar in (quote(open=10.001), quote(close=10.4)):
        assert order.score(.41, bar, 1., (None, .02, 1.e7), 10., [900, 1040]) == .41


def rows():
    return [dict(code=code, probability=base, activityShift=prior, liquidityScore=score)
            for code, base, prior, score in [('A', .6, .3, .38), ('B', .5, .45, .39), ('C', .4, .44, .41)]]


def test_allocate_known_quota_before_settlement_even_under_fifty_percent():
    batch = rows()
    order.rank(batch)
    assert [r['liquiditySelected'] for r in batch] == [False, False, True]
    assert [r['activityAtBaseQuota'] for r in batch] == [False, True, False]
    for item, y in zip(batch, (None, 0., .01)):
        item['move'] = y
    summary = order.compare([('2026-12-25', batch)], target='move')
    assert (summary['slots'], summary['quotes'], summary['samples']) == (1, 3, 2)
    assert summary['base'] == dict(correct=1, hits=0, falseAlarms=0, missing=1)
    assert summary['activity'] == dict(correct=0, hits=0, falseAlarms=1, missing=0)
    assert summary['trial'] == dict(correct=2, hits=1, falseAlarms=0, missing=0)
    diff = summary['vsBase']
    assert (diff['gain'], diff['confirmedGain'], diff['minGain'], diff['maxGain']) == (1, 1, 0, 1)
    assert (diff['minCorrectGain'], diff['maxCorrectGain']) == (0, 2)
    assert summary['vsActivity']['gain'] == 2
    assert 'directionInterval95' not in diff
    batch[0]['move'] = .02
    order.rank(batch)
    assert [r['liquiditySelected'] for r in batch] == [False, False, True]


def test_boundary_tie_uses_base_without_dropping_the_day_and_preserves_other_control():
    batch = rows()
    batch[1]['liquidityScore'] = .41
    order.rank(batch)
    assert [r['liquiditySelected'] for r in batch] == [True, False, False]
    assert [r['activityAtBaseQuota'] for r in batch] == [False, True, False]
    assert order.compare([('2026-12-25', batch)], target='move')['tied'] == 1
    for probability in (.5, .51):
        for r in batch:
            r['probability'] = probability
        order.rank(batch)
        assert all(r['liquiditySelected'] == (probability > .5) for r in batch)


def test_same_day_lists_share_resampling_blocks_but_keep_distinct_quotas():
    pairs = []
    for i in range(20):
        for suffix in ('a', 'b'):
            batch = rows()
            for item, y in zip(batch, (0., -.01, .01)):
                item['code'] += suffix
                item['move'] = y
            order.rank(batch)
            pairs.append((f'2026-12-{i + 1:02d}', batch))
    stats = order.compare(pairs, target='move')
    assert stats['days'] == 20 and stats['slots'] == 40 and stats['vsBase']['gain'] == 80
    assert stats['vsBase']['directionInterval95'] == pytest.approx([2 / 3, 2 / 3])
    assert stats['vsBase']['quotaInterval95'] == [1., 1.]
    assert stats['vsBase']['gainWithoutBest'] == 76
    assert stats == order.compare(reversed(pairs), target='move')
    with pytest.raises(ValueError):
        order.compare(pairs + pairs[:1], target='move')


def test_incomplete_or_duplicate_quotes_cannot_change_the_reservation():
    batch = rows()
    with pytest.raises(ValueError):
        order.rank(batch + [batch[0]])
    batch[1].pop('liquidityScore')
    with pytest.raises(ValueError):
        order.rank(batch)


def test_activity_quota_holds_prior_decisions_when_the_base_is_unanimous():
    batch = rows()
    batch[0]['activityShift'] = .56
    batch[1]['activityShift'] = .55
    order.rank_activity(batch)
    assert [r[order.ROTATED] for r in batch] == [False, True, True]
    for p in (.5, .6):
        for row, move in zip(batch, (.01, None, 0.)):
            row.update(probability=p, move=move)
        order.rank_activity(batch)
        assert [r[order.ROTATED] for r in batch] == [True, True, False]
        summary = order.compare_activity([('2026-12-25', batch)], target='move')
        assert summary['unanimousLists'] == 1 and summary['slots'] == 2
        assert summary['activity'] == summary['trial']
        assert summary['vsActivity']['gain'] == 0 and summary['vsUnrestricted']['gain'] == 2
    batch[0]['probability'] = .3
    batch[0]['liquidityScore'] = batch[1]['liquidityScore']
    order.rank_activity(batch)
    assert [r[order.ROTATED] for r in batch] == [True, True, False]
    summary = order.compare_activity([('2026-12-25', batch)], target='move')
    assert summary['unanimousLists'] == 0 and summary['tied'] == 1
    batch[0][order.ROTATED] = False
    with pytest.raises(ValueError, match='count'):
        order.compare_activity([('2026-12-25', batch)], target='move')


def test_activity_quota_requires_all_base_directions_and_distinct_symbols():
    batch = rows()
    with pytest.raises(ValueError):
        order.rank_activity(batch + batch)
    for bad in (None, True, float('nan'), 1.1):
        batch[0]['probability'] = bad
        with pytest.raises(ValueError):
            order.rank_activity(batch)


def test_pooled_choices_are_deduplicated_and_use_the_underlying_base_per_fee():
    data = rows()
    quotes = {r['code']: dict(baseProbability=r['probability'], activityShiftProbability=r['activityShift'],
                              probability=.1, liquidityScore=r['liquidityScore']) for r in data}
    quotes['B']['activityShiftProbability'] = .55
    groups = {'early': dict(costBps=10, rows=data[:2]), 'late': dict(costBps=10, rows=data[1:]),
              'other': dict(costBps=20, rows=[*data[1:], {'code': 'missing'}])}
    decisions = order.pooled(groups, quotes)
    assert {c for c, r in decisions[10].items() if r[order.ROTATED]} == {'C'}
    assert {c for c, r in decisions[20].items() if r[order.ROTATED]} == {'B'}
    assert all('rotationSelected' not in q for q in quotes.values())
    assert decisions == order.pooled(dict(reversed(groups.items())), quotes)
    quotes['A'].pop('liquidityScore')
    assert set(order.pooled(groups, quotes)) == {20}
    assert not order.pooled(groups, {})


def test_sealed_comparison_uses_identical_dates_for_primary_and_simple_baselines():
    current = rows()
    current[0]['activityShift'] = .6
    order.rank_activity(current)
    for row, move, primary in zip(current, [0., None, .01], [.4, .6, .5], strict=True):
        row.update(move=move, primary=primary)
    old = [dict(code='A', primary=.1, activityShift=.9, move=.02)]
    assert order.compare_frozen([('old', old)], target='move') is None
    result = order.compare_frozen([('old', old), ('today', current)], target='move')
    assert result['quotes'] == 3 and result['samples'] == 2 and result['days'] == 1
    assert result['primary'] == dict(slots=1, hits=0, falseAlarms=0, missing=1, correct=1)
    assert result['allUp'] == result['allNonUp'] == 1
    assert result['activity']['correct'] == 0 and result['trial']['correct'] == 2
    current[2].pop(order.ROTATED)
    with pytest.raises(ValueError, match='call count'):
        order.compare_frozen([('today', current)], target='move')
