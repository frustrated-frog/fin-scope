from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, early_review as review, verify
from finscope_market_data.long_horizon.execution import Order


def test_both_limits_must_match_same_tick_even_if_both_round_up():
    tick, valid = review.implied(np.array([11.06, 11.06, np.nan]), np.array([9.05, 9.06, 9.05]), 10)
    assert tick[0] == 1005 and valid.tolist() == [True, False, False]
    bars = np.zeros(3, dtype=early_prices.BAR)
    bars["close"] = [10.05, 10.05, 10.05]
    bars["volume"] = 50000
    bars["previous"] = [0., 12., 12.]
    bars["ex"] = True
    days = np.array(["2020-08-20", "2020-08-21", "2020-08-24"])
    counts, changes = review.review_column("300001", days, bars, np.full(3, 11.06), np.full(3, 9.05))
    assert counts["paired"] == 1 and changes[0]["day"] == days[1]
    assert bars["previous"].tolist() == [0., 10.05, 12.]
    assert bars["ex"].tolist() == [True, False, True]


def run(mark=12.18, cash=.633, verified=True):
    days = ("2018-05-31", "2018-06-01", "2018-06-04", "2018-06-05", "2018-06-06")
    code = "600641"
    terms = dict(ex=days[3], notice=days[0], record=days[2], verified=verified, cash=cash, shares=0.)
    bars = np.zeros((5, 1), dtype=early_prices.BAR)
    bars["opening"][:2] = bars["close"][:2] = bars["previous"][:2] = 12.81
    bars["volume"][:2] = 50000
    bars["opening"][-1] = bars["close"][-1] = bars["previous"][-1] = mark
    bars["volume"][-1] = 80000
    bars["ex"][-1] = True
    tape = SimpleNamespace(codes=[code], days=days, bars=bars, actions={(days[3], code): [terms]})
    account = review.ReviewedAccount(10000)
    for i in range(1, 5):
        orders = [Order(days[0], code, 100, True)] if i == 1 else []
        account.step(tape, {code: 0}, i, orders)
    data = dict(curve=account.curve, orders=account.events, capital=10000, contributions=account.contributions,
                selections=[dict(day=days[0], targets=[code])])
    return data, tape


def test_halt_mark_includes_only_announced_cash_without_minting_liquidity_or_a_trading_price():
    data, tape = run()
    verify.account(data, tape, 0)
    assert [o["kind"] for o in data["orders"]] == ["BUY", "HALT_CASH", "RESUMED"]
    assert data["orders"][1]["reference"] == 12.18
    assert not tape.bars[3, 0]["close"] and not tape.bars[3, 0]["volume"]
    assert data["curve"][2]["cash"] == data["curve"][0]["cash"]
    assert data["curve"][-1]["receivable"] == data["curve"][2]["receivable"] == 50.64
    assert data["curve"][2]["stale"] == 1
    assert not data["curve"][-1].get("unresolved")
    changed = deepcopy(data)
    changed["orders"][1]["reference"] = 12.19
    with pytest.raises(ValueError, match="停牌除息"):
        verify.account(changed, tape, 0)


def test_carry_is_history_only_while_unverified_or_conflicting_marks_remain_pending():
    first, _ = run()
    other, _ = run(mark=12.24)
    assert first["curve"][:3] == other["curve"][:3]
    assert other["curve"][-1]["unresolved"] == 1
    failed, tape = run(verified=False)
    verify.account(failed, tape, 0)
    assert failed["curve"][2]["unresolved"] == 1 and failed["curve"][-1]["receivable"] == 0
