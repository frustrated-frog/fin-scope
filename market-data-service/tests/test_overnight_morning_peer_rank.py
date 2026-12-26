import numpy as np
import pytest

from finscope_market_data.overnight import morning_peer_features as features, morning_peer_rank as rank
from test_overnight_morning_scan import CODES, DATES, market
from test_overnight_opening_scan import bar


def matrix(source, cut='14:30'):
    panel, prefixes = features.collect(source, DATES[:len(source)], list(reversed(CODES)))
    inputs = features.inputs(panel.x[cut], prefixes[cut], features.history(panel.mornings))
    return inputs, panel


def test_prefixes_stop_at_the_issue_and_rolling_returns_stop_at_the_same_morning():
    source = market(DATES[:10])
    before, panel = matrix(source)
    row = dict(zip(features.COLUMNS, before[6, 0], strict=True))
    assert len(row) == 51
    assert row['logAmount'] == pytest.approx(np.log1p(42 * 5_000_000))
    assert row['morning'] == pytest.approx(.03)
    assert row['up5'] == 1.
    assert np.isnan(row['up20'])
    assert np.isnan(before[:6]).all()
    source[6][1][CODES[0]] = dict(source[6][1][CODES[0]], **{'14:45': bar(DATES[6], '14:45', 9.9)})
    source[7][1][CODES[0]] = dict(source[7][1][CODES[0]], **{'10:00': bar(DATES[7], '10:00', 9.9)})
    after, changed = matrix(source)
    np.testing.assert_array_equal(before[:7], after[:7])
    assert changed.prices[6, 0] < 0 < panel.prices[6, 0]
    later, _ = matrix(source, '14:45')
    assert later[6, 0, features.COLUMNS.index('price')] == 9.9
    assert later[6, 1, features.COLUMNS.index('price')] == 10.3


def test_ten_oclock_history_leaves_missing_dates_in_place_and_counts_real_flats():
    marks = np.array([.4, np.nan, 0., -.02, .04, np.nan, np.nan, np.nan])[:, None]
    bounded, size, up, flat, *longer = features.history(marks)
    assert np.isnan(up[2, 0])
    assert up[3, 0] == pytest.approx(1 / 3)
    assert flat[3, 0] == pytest.approx(1 / 3)
    assert bounded[3, 0] == pytest.approx(.01)
    assert size[3, 0] == pytest.approx(.14)
    assert np.isnan(bounded[-1, 0])
    assert all(np.isnan(a).all() for a in longer)


def data(days=100):
    rng = np.random.default_rng(2026)
    x = rng.normal(size=(days, 24, len(features.COLUMNS)))
    return x, np.sign(x[:, :, 1])


def test_training_gives_each_session_unit_weight_and_holds_out_unfinished_outcomes():
    x, y = data(250)
    y[20, :4] = np.nan
    y[21, :5] = np.nan
    y[22] = 0.
    y[22, 0] = 1.
    x[23, :6] = np.nan
    rows, labels, weights, signals = rank.training(x, y, 248)
    assert (min(signals), max(signals)) == (8, 246)
    assert 21 not in signals and 23 not in signals
    assert (signals == 20).sum() == 20
    assert labels[signals == 22][0] == pytest.approx(23 / 24)
    total = np.bincount(signals, weights=weights)
    np.testing.assert_allclose(total[total > 0], 1.)
    np.testing.assert_allclose(np.bincount(signals, weights=labels * weights), 0., atol=1.e-14)
    np.testing.assert_array_equal(rows[signals == 20], x[20, 4:])


def test_fit_is_deterministic_and_ignores_current_and_future_results():
    x, y = data()
    first, info = rank.fit(x, y, 95, DATES[:101])
    assert info['lastOutcome'] == DATES[94]
    assert info['trainingDays'] == 94
    probe = x[97].copy()
    x[94:] = np.nan
    y[94:] = -y[94:]
    second, check = rank.fit(x, y, 95, DATES[:101])
    assert info == check
    p = first.predict(probe, num_threads=1)
    np.testing.assert_array_equal(p, second.predict(probe, num_threads=1))
    assert p[probe[:, 1] > 0].mean() > p[probe[:, 1] < 0].mean()


def test_missing_measurements_short_training_and_inconsistent_dates_are_rejected():
    x, y = data()
    with pytest.raises(ValueError, match='measurements'):
        features.inputs(x, np.empty((1, 1, 1)), [])
    with pytest.raises(ValueError, match='Insufficient dates'):
        rank.training(x, y, 80)
    with pytest.raises(ValueError, match='range'):
        rank.training(x, y[:-1], 95)
    with pytest.raises(ValueError, match='Overlapping'):
        rank.fit(x, y, 95, [DATES[0]] * 101)


def test_protected_edges_include_all_ties_and_middle_preserves_the_exact_quota():
    p = dict(enumerate([.1, .2, .3, .3, .45, .5, .51, .68, .7, .7, .8, .9]))
    scores = {i: -i for i in p}
    assigned = rank.redistribute(p, scores)
    assert sorted(assigned.values()) == sorted(p.values())
    assert sorted(i for i in p if assigned[i] != p[i]) == [4, 5, 6, 7]
    assert assigned[5] == .51 and assigned[6] == .5
    assert p[5] == .5 and p[6] == .51
    assert rank.redistribute(dict(reversed(p.items())), scores) == assigned


def test_unresolved_tie_never_uses_code_or_input_order_to_allocate_different_slots():
    p = dict(enumerate([.1, .2, .3, .4, .4, .6, .7, .8, .9]))
    scores = {i: 1. for i in p}
    scores[5] = 0.
    assert rank.redistribute(p, scores) == p
    scores[5] = np.nan
    with pytest.raises(ValueError, match='complete'):
        rank.redistribute(p, scores)
    with pytest.raises(ValueError, match='complete'):
        rank.redistribute(p, {})


@pytest.mark.parametrize('values', [[], [.4] * 6, [.1, .2, .3, .5, .6, .7, .8], [.4] * 4 + [.5] * 6])
def test_small_or_one_sided_lists_are_unchanged(values):
    p = dict(enumerate(values))
    assert rank.redistribute(p, {i: -i for i in p}) == p
