from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, income_timing as stress, ledger, market, verify


def sample():
    dates = ("2024-01-31", "2024-02-01", "2024-02-02", "2024-02-05", "2024-02-06", "2024-02-07")
    bars = np.zeros((len(dates), 1), dtype=early_prices.BAR)
    bars["opening"][:, 0] = bars["close"][:, 0] = [10, 10.1, 10.2, 10.3, 10.4, 10.5]
    bars["previous"] = 10.
    bars["volume"] = 10_000_000
    tape = market.Tape(dates, ("600000",), bars, np.ones(6), np.ones(6), {}, {}, {})
    inputs = (tape, {d: i for i, d in enumerate(dates)}, {"600000": 0}, [dict(day=dates[0], targets=["600000"])])
    return inputs


def test_same_signal_size_across_holiday_and_exact_delayed_open_with_independent_costs():
    inputs = sample()
    tape = inputs[0]
    metrics, records, checks = stress.replay_one(*inputs, 0, 5, ledger.Account)
    assert len(records) == checks["accounts"] == checks["priceChecks"] == 10
    assert checks["accountDays"] == 50
    assert len({v["orders"][0]["planned"] for v in records.values()}) == 1
    for key, (cost, lag) in stress.GRID.items():
        order = records[key]["orders"][0]
        assert order["signal"] == tape.days[0] and order["day"] == tape.days[lag]
        assert order["opening"] == tape.bars[lag, 0]["opening"]
        assert metrics["cost1_day" + str(lag)]["net"] > metrics["cost2_day" + str(lag)]["net"]
        assert records[key]["selections"] == inputs[-1]
    original = {case: deepcopy(records[key]) for key, case in stress.CONTROLS.items()}
    stress.check_control(records, original)
    original["base"]["orders"][0]["planned"] += 100
    with pytest.raises(ValueError, match="逐笔"):
        stress.check_control(records, original)
    with pytest.raises(ValueError, match="缺少选股信号"):
        verify.account(records["cost1_day5"], tape, 0, delay=4)
    with pytest.raises(ValueError, match="压力情景"):
        verify.account(records["cost1_day5"], tape, 0, delay=6)


def test_suspension_does_not_move_an_order_to_a_different_start_and_truncation_cannot_hide_orders():
    inputs = sample()
    tape = inputs[0]
    tape.bars["opening"][2, 0] = 0
    metrics, records, _ = stress.replay_one(*inputs, 0, 5, ledger.Account)
    skipped = records["cost1_day2"]["orders"]
    assert len(skipped) == 1 and skipped[0]["reason"] == "NO_OPEN"
    assert not metrics["cost1_day2"]["fills"] and metrics["cost1_day2"]["net"] == 0
    with pytest.raises(ValueError, match="遗漏委托"):
        stress.replay_one(*inputs, 0, 4, ledger.Account)
    with pytest.raises(ValueError, match="目标名单"):
        stress.replay_one(*inputs[:3], [], 0, 5, ledger.Account)


def test_all_starts_keep_original_benchmarks_and_ties_do_not_win():
    rows = [dict(references={"510300": .02, "510880": .01}) for _ in range(3)]
    trials = [dict(accounts={k: dict(net=net, unresolved=0, pending=0) for k in stress.GRID})
              for net in (.02, .015, -.04)]
    out = stress.summarize("past", rows, trials)
    assert len(out) == 10
    assert all(not x["leads"] and x["wins"] == {"510880": 1, "510300": 0}
               and x["losses"] == 1 and x["minimum"] == -.04 for x in out.values())
