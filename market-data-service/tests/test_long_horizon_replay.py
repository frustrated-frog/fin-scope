from datetime import date

import numpy as np
import pytest

from finscope_market_data.long_horizon import market, protocol, replay, signals


def fixture_tape():
    days = tuple(protocol.dates(date(2022, 3, 11)))
    codes = tuple(f"{i:06}" for i in range(1, 181))
    shape = len(days), len(codes)
    bars = np.zeros(shape, dtype=market._BAR)
    rng = np.random.default_rng(711)
    moves = rng.uniform(-.03, .03, size=shape)
    prices = 15 * np.cumprod(1 + moves, axis=0)
    bars["close"] = prices
    bars["previous"] = prices / (1 + moves)
    bars["opening"] = bars["previous"]
    bars["amount"] = rng.uniform(6e7, 4e8, size=shape)
    bars["volume"] = bars["amount"] / prices
    index = np.ones(len(days))
    values = {day: {} for day in protocol.signals(days)}
    return market.Tape(days, codes, bars, index, index, {}, values, {})


def test_replay_is_self_financing_continuous_and_a_future_delisting_cannot_change_history():
    tape = fixture_tape()
    group = replay.replay(tape)
    assert set(group) == set(signals.LABELS)
    base, stress, delayed, small, large, *matched = group["L1"]
    assert len(matched) == protocol.MATCHES
    assert not delayed.account.curve[0]["holdings"] and delayed.account.curve[1]["holdings"]
    assert small.capital < base.capital < large.capital
    assert base.account.curve[0]["fees"] < stress.account.curve[0]["fees"]
    assert sum(sum(p.values()) for p in base.account.contributions) == pytest.approx(
        base.account.equity - base.capital, abs=.01)
    assert len(base.selections) == 3
    assert all(o["signal"] < o["day"] for o in base.account.events if "signal" in o)
    assert all(not set(p.pairs.values()).intersection(base.selections[-1]["targets"]) for p in matched)
    last_month = tape.days.index("2022-03-01")
    selected = tape.codes.index(base.selections[0]["targets"][0])
    tape.bars[last_month:, selected] = np.zeros((), dtype=market._BAR)
    changed = replay.replay(tape)
    for key, portfolios in group.items():
        for original, other in zip(portfolios, changed[key], strict=True):
            assert original.account.curve[:-9] == other.account.curve[:-9]
    assert changed["L1"][0].selections == base.selections


def test_monthly_sample_below_minimum_stops_instead_of_publishing_a_partial_study():
    tape = fixture_tape()
    tape.bars[0:, :90]["volume"] = 0
    with pytest.raises(ValueError, match="不足"):
        replay.replay(tape)
