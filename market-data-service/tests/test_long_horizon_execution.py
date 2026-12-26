from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon.execution import Order, Print, fees, fill, limit_width, plan
from finscope_market_data.long_horizon.ledger import Account, Position, entitlement
from finscope_market_data.long_horizon.market import _BAR

SIGNAL = "2023-08-25"
OPEN = "2023-08-28"
CODE = "600001"
COLUMNS = {CODE: 0}


def tape():
    days = [SIGNAL, OPEN, "2023-08-29", "2023-08-30"]
    bars = np.zeros((len(days), 1), dtype=_BAR)
    bars["opening"] = bars["close"] = bars["previous"] = 10
    bars["volume"] = 10_000_000
    return SimpleNamespace(days=days, bars=bars, actions={})


def test_fees_respect_both_changes_and_only_stress_the_variable_assumptions():
    assert fees("2022-04-28", 100_000., False, 1) == 132.
    assert fees("2022-04-29", 100_000., False, 1) == 131.
    assert fees(SIGNAL, 100_000., False, 1) == 131.
    assert fees(OPEN, 100_000., False, 1) == 81.
    assert fees(OPEN, 100_000., True, 1) == 31.
    assert fees(OPEN, 100_000., False, 2) == 111.
    assert fees(OPEN, 1_000., True, 2) == 10.01
    assert limit_width(CODE, True, "2026-07-03") == .05
    assert limit_width(CODE, True, "2026-07-06") == .1
    assert limit_width("300001", True, SIGNAL) == .2


def test_round_to_cents_after_decimal_multiplication_for_odd_lots_and_minimum_commission():
    # A 49% share distribution and a later round-lot adjustment can leave a 398-share balance.
    order = Order("2023-07-31", "002932", 398, False)
    result = fill(order, Print(25.10, 25.10, False, 5_000_000), "2023-08-01", 0., 398, 1)
    assert result == (398, 25.0875, 9984.83, 15.08, None)
    assert fees(OPEN, 17050., True, 1) == 5.29
    assert fees(OPEN, 17050., True, 2) == 10.40


def test_target_is_fixed_before_open_and_reduces_only_for_cash_or_prior_volume():
    order, = plan(SIGNAL, [CODE], {CODE: 10}, {}, 10_000, .95, .01)
    assert order.quantity == 900
    assert fill(order, Print(9.2, 10, False, 5_000_000), OPEN, 10_000, 0, 1)[0] == 900
    assert fill(order, Print(10., 10, False, 15_000), OPEN, 10_000, 0, 1)[::4] == (100, "CAPACITY")
    assert fill(order, Print(10., 10, False, 5_000_000), OPEN, 2_000, 0, 1)[::4] == (100, "CASH")
    with pytest.raises(ValueError, match="晚于"):
        fill(order, Print(10., 10., False, 100_000), SIGNAL, 10_000, 0, 1)
    assert plan(SIGNAL, ["688001"], {"688001": 10}, {}, 1500, .95, .01)[0].quantity == 0
    assert plan(SIGNAL, [CODE], {CODE: 10}, {CODE: Position(100)}, 10_000, .11, .03) == []


@pytest.mark.parametrize("buy,price,volume,available,reason", [
    (True, 11., 100_000, 0, "LIMIT"), (False, 9., 100_000, 100, "LIMIT"),
    (True, 0., 100_000, 0, "NO_OPEN"), (True, 10., 0, 0, "NO_VOLUME"),
    (False, 10., 100_000, 0, "T_PLUS_ONE"),
])
def test_adverse_limits_suspensions_and_t_plus_one(buy, price, volume, available, reason):
    event = fill(Order(SIGNAL, CODE, 100, buy), Print(price, 10., False, volume),
                 OPEN, 10_000, available, 1)
    assert event[0] == 0 and event[-1] == reason


def test_open_result_is_independent_of_future_close_turnover_and_volume():
    source = tape()
    first, second = Account(10000), Account(10000)
    buy = [Order(SIGNAL, CODE, 500, True)]
    first.step(source, COLUMNS, 1, buy)
    source.bars[1, 0]["close"] = 9.5
    source.bars[1, 0]["volume"] = 1
    source.bars[1, 0]["amount"] = 10
    second.step(source, COLUMNS, 1, buy)
    assert first.events == second.events
    assert first.equity - second.equity == 250.


def test_ownership_precedes_sale_and_same_day_bonus_is_not_spendable_or_saleable():
    source = tape()
    a = Account(10_000)
    a.step(source, COLUMNS, 1, [Order(SIGNAL, CODE, 500, True)])
    assert a.equity == 9992.45
    ex = source.days[2]
    source.actions[ex, CODE] = [dict(verified=True, record=OPEN, ex=ex, cash=.10, shares=.1)]
    b = source.bars[2:, 0]
    b["opening"] = b["previous"] = b["close"] = 9
    a.step(source, COLUMNS, 2, [Order(OPEN, CODE, 550, False)])
    assert a.receivable == 40 and a.positions[CODE].quantity == 50
    assert a.events[-1]["filled"] == 500 and a.events[-1]["reason"] == "T_PLUS_ONE"
    a.step(source, COLUMNS, 3, [Order(ex, CODE, 50, False)])
    assert a.positions == {} and a.cash + 40 == pytest.approx(a.equity)
    assert sum(changes[CODE] for changes in a.contributions) == pytest.approx(a.equity - 10_000)
    buyer = Account(10_000)
    buyer.step(source, COLUMNS, 2, [Order(OPEN, CODE, 500, True)])
    assert buyer.receivable == 0 and buyer.positions[CODE].quantity == 500


def test_unknown_terms_and_ex_price_gaps_cannot_create_fictitious_dividends():
    pos = Position(quantity=1000, mark=10.)
    record = dict(verified=True, record=SIGNAL, ex=OPEN, cash=.5, shares=0.)
    assert entitlement(pos, [], OPEN, SIGNAL, 9., False) == (0., 0, "UNEXPLAINED")
    assert entitlement(pos, [record], OPEN, SIGNAL, 9., True) == (0., 0, "CONFLICT")
    assert entitlement(pos, [record], OPEN, SIGNAL, 9.51, True) == (400., 0, "BASIS_GAP")
    assert entitlement(pos, [record], OPEN, OPEN, 9.50, True) == (0., 0, "UNVERIFIED")


def test_disappearance_is_marked_and_written_down_without_a_sale():
    a = Account(10_000)
    source = tape()
    source.bars[1, 0]["exit"] = True
    a.step(source, COLUMNS, 1, [Order(SIGNAL, CODE, 100, True)])
    assert not a.positions and a.curve[-1]["RISK"] == 1
    a = Account(10_000)
    source.bars[1, 0]["exit"] = False
    a.step(source, COLUMNS, 1, [Order(SIGNAL, CODE, 100, True)])
    source.bars[2, 0]["exit"] = True
    a.step(source, COLUMNS, 2, [])
    source.bars[3, 0] = np.zeros((), dtype=_BAR)
    a.step(source, COLUMNS, 3, [Order(source.days[2], CODE, 100, False)])
    assert a.curve[-1]["writeDowns"] == 1 and a.curve[-1]["rejected"] == 1
    assert a.equity == a.cash and a.positions[CODE].quantity == 100
