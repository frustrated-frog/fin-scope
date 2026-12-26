import itertools

import numpy as np
import pytest

from finscope_market_data.overnight import direction_dataset, morning_intraday_rank as rank


def features():
    vector = [0.] * len(direction_dataset.FEATURES)
    vector[direction_dataset.FEATURES.index('MEAN_INTRADAY_5')] = .02
    vector[direction_dataset.FEATURES.index('MEAN_OVERNIGHT_5')] = -.01
    return vector


def test_rank_uses_only_available_mornings_counts_flat_and_bounds_each_move():
    moves = np.full(60, np.nan)
    moves[:29] = 0.
    assert rank.profile(features(), moves) is None
    moves[29:32] = [-.12, .09, .03]
    assert rank.profile(features(), moves) == pytest.approx((.03, .03 / 32))
    with pytest.raises(ValueError, match='sixty'):
        rank.profile(features(), moves[:-1])
    moves[-1] = np.inf
    with pytest.raises(ValueError, match='sixty'):
        rank.profile(features(), moves)


def test_exact_call_count_and_outer_ties_survive_reordering_and_missing_profiles():
    p = dict(enumerate([.1, .2, .3, .3, .4, .5, .53, .6, .7, .7, .8, .9]))
    pairs = {k: (-k, -k) for k in p}
    pairs[5] = None
    expected = {**p, 4: .6, 6: .53, 7: .4}
    assert rank.redistribute(p, pairs) == expected
    assert rank.redistribute(dict(reversed(p.items())), pairs) == expected
    assert p[4] == .4 and p[5] == .5
    assert sorted(expected.values()) == sorted(p.values())


def test_two_rank_votes_have_equal_weight_and_prior_probability_breaks_ties():
    p = dict(enumerate([.1, .2, .3, .5, .51, .7, .8, .9]))
    pairs = {k: (-k * 1e6, k) for k in p}
    assert rank.redistribute(p, pairs) == p
    pairs[3] = (-3e6, 5)
    assert rank.redistribute(p, pairs) == {**p, 3: .51, 4: .5}


def test_unresolved_tie_never_depends_on_code_or_mapping_order():
    p = dict(enumerate([.1, .2, .3, .4, .4, .6, .7, .8, .9]))
    pairs = {k: (k, k) for k in p}
    pairs[3] = pairs[4] = (10, 10)
    for order in itertools.permutations([3, 4, 5]):
        items = {k: p[k] for k in (0, 1, 2, *order, 6, 7, 8)}
        assert rank.redistribute(items, pairs) == p


@pytest.mark.parametrize('base', [[], [.5] * 20, [.3] * 4 + [.6] * 3, [.01 * k for k in range(10)]])
def test_short_neutral_or_one_sided_lists_keep_every_original_probability(base):
    p = dict(enumerate(base))
    assert rank.redistribute(p, {k: (-k, -k) for k in p}) == p


def test_refuse_partial_or_invalid_issued_lists():
    with pytest.raises(ValueError, match='one probability'):
        rank.redistribute({'a': .6}, {})
    for invalid in (np.nan, 1.01, True):
        with pytest.raises(ValueError, match='one probability'):
            rank.redistribute({'a': invalid}, {'a': None})
