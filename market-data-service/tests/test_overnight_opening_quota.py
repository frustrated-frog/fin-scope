from itertools import product

import pytest

from finscope_market_data.overnight import opening_quota


def row(code, base, trial, move=None):
    return {'code': code, 'base': base, 'trial': trial, 'move': move}


def compare(batches):
    return opening_quota.compare(batches, base='base', trial='trial', target='move')


def test_unsettled_slots_stay_reserved_and_only_changed_names_affect_the_bounds():
    rows = [row('shared', .9, .8), row('out', .6, .1), row('rise', .55, .2, .03),
            row('in', .5, .45), row('flat', .49, .34, 0.), row('unused', .48, .24, .05)]
    before, after = opening_quota.reserve(rows, 'base', 'trial')
    assert before == {'shared', 'out', 'rise'} and after == {'shared', 'in', 'flat'}
    report = compare([('a', rows)])
    assert report['slots'] == 3 and report['replaced'] == 2
    assert report['baseUp'] == 1 and report['trialUp'] == 0 and report['confirmedGain'] == -1
    assert report['baseMissing'] == report['trialMissing'] == 2
    assert report['removedMissing'] == report['addedMissing'] == 1
    assert report['gainWithoutBest'] is None
    gains = []
    for labels in product([0., .01], repeat=3):
        completed = [dict(r) for r in rows]
        for index, move in zip((0, 1, 3), labels):
            completed[index]['move'] = move
        assert opening_quota.reserve(completed, 'base', 'trial') == (before, after)
        gains.append(compare([('a', completed)])['confirmedGain'])
    assert (report['minGain'], report['maxGain']) == (min(gains), max(gains)) == (-2, 0)


def test_distinct_lists_keep_their_slots_and_same_day_swaps_are_combined_before_removing_best_day():
    better = [row('A', .55, .2, 0.), row('B', .49, .4, .01)]
    worse = [row('C', .9, .48, .02), row('D', .5, .49, -.02)]
    batches = [('1', better), ('1', worse), ('2', better), ('3', [row('E', .5, .5, .3)])]
    result = compare(batches)
    assert result == compare(reversed(batches))
    assert result['days'] == 3 and result['slots'] == result['replaced'] == 3
    assert result['baseUp'] == 1 and result['trialUp'] == 2
    assert result['confirmedGain'] == result['minGain'] == result['maxGain'] == 1
    assert result['gainWithoutBest'] == 0


def test_boundary_ties_and_missing_methods_skip_whole_lists_without_using_stock_codes():
    tied = [row('A', .6, .47, .01), row('B', .49, .47, .02)]
    missing = [row('C', .56, .51), row('D', .41, None)]
    all_called = [row('E', .81, .42), row('F', .9, .42, 0.)]
    result = compare([('1', tied), ('1', missing), ('1', all_called), ('2', [])])
    assert result['tied'] == result['incomplete'] == 1
    assert result['slots'] == result['quotes'] == 2 and result['replaced'] == 0
    assert result['baseMissing'] == result['trialMissing'] == 1
    assert result['minGain'] == result['maxGain'] == 0


def test_rejects_overlapping_quotes_and_invalid_inputs():
    valid = row('A', .8, .7, .01)
    for batches in ([('1', [valid, valid])], [('1', [valid]), ('1', [valid])]):
        with pytest.raises(ValueError, match='Duplicate'):
            compare(batches)
    for key, value in [('trial', float('nan')), ('base', 1.1), ('move', float('inf')), ('move', -1)]:
        with pytest.raises(ValueError, match='Invalid'):
            compare([('1', [{**valid, key: value}])])


def test_closed_review_marks_swaps_and_never_scores_an_excluded_or_pending_quote():
    rows = [dict(row('A', .6, .4), status='EX_DATE', actualMove=.12),
            dict(row('B', .5, .48), status='SETTLED', actualMove=.01),
            dict(row('C', .7, .7), status='PENDING', actualMove=.03),
            {'code': 'D', 'status': 'NO_QUOTE'}]
    result = opening_quota.review(rows, base='base', trial='trial')
    assert result['status'] == 'READY' and result['quotes'] == 3 and result['slots'] == 2
    assert result['added'] == ['B'] and result['removed'] == ['A']
    assert result['baseMissing'] == 2 and result['trialMissing'] == 1
    assert (result['baseUp'], result['trialUp'], result['minGain'], result['maxGain']) == (0, 1, 0, 1)
    assert opening_quota.review(rows, base='base', trial='unknown') is None
    assert opening_quota.review(rows * 2, base='base', trial='trial') == {'status': 'INCOMPLETE'}
    rows[1]['trial'] = .4
    assert opening_quota.review(rows, base='base', trial='trial') == {'status': 'TIED'}
    del rows[0]['trial']
    assert opening_quota.review(rows, base='base', trial='trial') == {'status': 'INCOMPLETE'}
