import itertools

import pytest

from finscope_market_data.overnight import opening_liquidity, opening_supported as supported


def calls(values):
    rows = [dict(code=code, probability=base, activityShift=activity, liquidityScore=score)
            for code, base, activity, score in values]
    opening_liquidity.rank_activity(rows)
    supported.choose(rows)
    return rows


def test_decisions_change_count_only_with_base_support_and_never_consult_labels():
    values = [('A', .6, .49, .5), ('B', .49, .52, .6), ('C', .48, .46, .7)]
    for permutation in itertools.permutations(values):
        rows = calls(permutation)
        assert {r['code'] for r in rows if r[supported.SELECTED]} == {'B', 'C'}
        assert {r['code'] for r in rows if r[supported.BASE_CONTROL]} == {'A', 'B'}
        assert {r['code'] for r in rows if r[supported.ACTIVITY_CONTROL]} == {'A', 'B'}
    rows = calls([('A', .5, .51, .4), ('B', .49, .5, .7)])
    assert [r[supported.SELECTED] for r in rows] == [True, False]
    assert supported.compare([('day', rows)], target='move')['fallbackLists'] == 1
    up = calls([('A', .55, .45, .6), ('B', .7, .6, .5)])
    assert [r[supported.SELECTED] for r in up] == [True, False]


def test_missing_label_keeps_both_control_slots_and_measures_the_cost_of_missed_rises():
    rows = calls([('A', .6, .62, .48), ('B', .58, .51, .50), ('C', .53, .46, .57), ('D', .48, .42, .59)])
    for row, move in zip(rows, [.01, 0., .02, None], strict=True):
        row.update(move=move, priceMove=move or 0.)
    result = supported.compare([('day', rows)], target='move')
    assert result['trial'] == dict(calls=2, correct=2, hits=1, falseAlarms=0, missing=1)
    assert result['vsBase']['added'] == 1 and result['vsBase']['removed'] == 2
    assert result['vsBase']['gain'] == 0 and result['vsBase']['confirmedGain'] == -1
    assert result['vsBase']['minCorrectGain'] == -1 and result['vsBase']['maxCorrectGain'] == 1
    assert result['matched']['base']['calls'] == result['matched']['trial']['calls'] == 2
    assert result['matched']['vsBase']['replaced'] == 2
    price = supported.compare([('day', rows)], target='priceMove')
    assert price['trial']['missing'] == 0 and price['vsBase']['gain'] == -1
    assert price['matched']['vsBase']['replaced'] == 2
    assert price['trial']['falseAlarms'] == 1 and price['trial']['hits'] == 1


def test_control_ties_drop_only_matched_list_and_days_with_no_calls_are_kept():
    tied = calls([('A', .6, .51, .6), ('B', .6, .49, .4)])
    empty = calls([('C', .4, .5, .6)])
    assert all(r[supported.BASE_CONTROL] is None and r[supported.ACTIVITY_CONTROL] is None for r in tied)
    assert supported.compare([('1', tied)], target='move')['matched'] is None
    for r in tied + empty:
        r['move'] = 0.
    batches = [(str(i), rows) for i in range(20) for rows in (tied, empty)]
    result = supported.compare(batches, target='move')
    assert result['days'] == 20 and result['samples'] == 60
    assert result['tiedLists'] == result['matched']['samples'] == 20
    assert result['matched']['trial']['calls'] == 0
    assert result['vsBase']['directionInterval95'] == pytest.approx([1 / 3, 1 / 3])
    assert 'quotaInterval95' not in result['vsBase']
    assert 'quotaInterval95' not in result['matched']['vsBase']


def test_refuse_invalid_forecast_duplicate_outcome_or_changed_control_count():
    rows = calls([('A', .6, .51, .6), ('B', .4, .49, .4)])
    with pytest.raises(ValueError, match='Duplicate'):
        supported.choose(rows + rows)
    with pytest.raises(ValueError, match='Invalid supported direction input'):
        supported.choose([{**rows[0], 'liquidityScore': float('nan')}])
    with pytest.raises(ValueError, match='Repeated'):
        supported.compare([('day', rows), ('day', rows)], target='move')
    rows[0][supported.BASE_CONTROL] = False
    with pytest.raises(ValueError, match='count'):
        supported.compare([('day', rows)], target='move')
    supported.choose(rows)
    rows[0]['move'] = float('nan')
    with pytest.raises(ValueError, match='outcome'):
        supported.compare([('day', rows)], target='move')
