from random import Random
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import market, signals


def base_sample():
    bars = np.zeros((64, 6), dtype=market._BAR)
    bars["previous"] = 10
    bars["opening"] = 10
    bars["close"] = 10
    bars["amount"] = 60_000_000
    bars["volume"] = 6_000_000
    return SimpleNamespace(bars=bars, codes=("000001", "000002", "000003", "300001", "600001", "688001"))


def test_selection_preserves_main_star_and_gem_and_excludes_only_as_of_data():
    tape = base_sample()
    tape.bars[1, 0]["volume"] = 0
    tape.bars[60, 1]["risk"] = True
    tape.bars[60, 4]["exit"] = True
    tape.bars[61:] = np.zeros((), dtype=market._BAR)
    tape.bars[60, 5]["close"] = 5.05
    tape.bars[60, 5]["previous"] = 5
    asof = signals.sample(tape, 60)
    assert asof.codes.tolist() == ["000003", "300001", "688001"]
    assert asof.returns[-1, -1] == pytest.approx(.01)
    tape.bars[61:]["close"] = 1000
    tape.bars[61:]["risk"] = True
    assert np.array_equal(asof.returns, signals.sample(tape, 60).returns)
    with pytest.raises(ValueError, match="61"):
        signals.sample(tape, 59)


def test_lottery_and_downside_are_separate_and_missing_values_are_neutral():
    frame = signals.sample(base_sample(), 60)
    frame.returns[-2, 0] = .1
    frame.returns[-5, 1] = -.08
    values = signals.scores(frame, {})
    assert values["DOWNSIDE"][0] == values["DOWNSIDE"][2] > values["DOWNSIDE"][1]
    assert values["L1"][0] < values["L1"][2]
    assert np.array_equal(values["UNBUFFERED"], values["L1"])
    assert np.allclose(values["L4"], values["L1"] / 2 + .25)
    assert all(np.isfinite(v).all() for v in values.values())
    ratios = {"000001": (10., 2.), "000002": (-20., 1.), "300001": (None, None), "600001": (0., None)}
    assert signals.value_scores(frame.codes, ratios).tolist() == [1., 0., .5, .5, .5, .5]


def test_latest_week_does_not_strengthen_the_trend_and_quiet_pullback_helps_reversal():
    frame = signals.sample(base_sample(), 60)
    frame.returns[:-5, 0] = .01
    frame.returns[-5:, 1] = .02
    frame.amounts[-5:, 2] *= .1
    before = signals.scores(frame, {})
    assert before["L3"][0] > before["L3"][1]
    assert before["L2"][2] > before["L2"][3]
    frame.returns[-5:, 0] = -.03
    after = signals.scores(frame, {})
    assert np.allclose(2 * before["L3"] - before["L1"], 2 * after["L3"] - after["L1"])


def test_correlation_cap_and_stable_tied_ranks_ignore_unobserved_future_codes():
    frame = signals.sample(base_sample(), 60)
    frame.returns[:, :3] = np.linspace(-.02, .02, 60)[:, None]
    score = np.ones(6)
    ranked = signals.ranks(frame, score, [])
    assert ranked == ["000001", "000002", "300001", "600001", "688001"]
    assert signals.ranks(frame, score, ["000003"])[0] == "000003"
    assert signals.ranks(frame, score, ["000003"], buffered=False) == ranked


def test_match_never_uses_a_target_another_peer_or_a_different_board():
    frame = signals.sample(base_sample(), 60)
    groups = signals.strata(frame)
    targets = ["000001", "000002", "300001", "688001"]
    peers = signals.paired(targets, groups, {"000001": "000003", "000002": "000001"}, Random(2))
    assert peers == {"000001": "000003", "000002": "600001"}
    assert signals.paired(targets, groups, peers, Random(13)) == peers


def test_prior_recovery_code_is_run_with_and_without_its_original_confirmation():
    frame = signals.sample(base_sample(), 60)
    frame.returns[:-5, 0] = .005
    frame.returns[-5:-1, 0] = -.01
    frame.returns[-1, 0] = -.001
    inputs = signals.recovery_inputs(frame)
    assert signals.recovery(inputs, {}, 250_000, control=False)["ranked"] == []
    assert signals.recovery(inputs, {}, 250_000, control=True)["ranked"] == ["000001"]
    frame.returns[-1, 0] = .01
    confirmed = signals.recovery(signals.recovery_inputs(frame), {}, 250_000, control=False)
    assert confirmed["ranked"] == ["000001"] and confirmed["slots"] == 3
