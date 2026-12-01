import pytest

from finscope_market_data.paper import strategy_ledger as ledger
from finscope_market_data.paper.managed_engine import initial
from test_managed_portfolio import spec


def test_transfer_at_nav_preserves_performance_and_reconciles_cash():
    state = initial(spec())
    ledger.open_ledger(state, {"1": .5, "2": .5})
    ledger.trade(state, "2", "A", 0, 1000, 10000., 5.)
    state["owners"]["A"] = {"2": 1000}
    state["marks"]["A"] = 11.
    before = ledger.valuation(state, "2")
    ledger.transfer(state, "1", "2", 10000, "day1")
    after = ledger.valuation(state, "2")
    assert after["equity"] == before["equity"] + 10000
    assert after["nav"] == pytest.approx(before["nav"])
    assert after["profit"] == before["profit"] == 995.
    state["owners"]["A"] = {"1": 500, "2": 500}
    ledger.cross(state, "A", {"2": 1000}, 11., "day2")
    row = ledger.valuation(state, "2")
    assert row["nav"] == pytest.approx(before["nav"])
    assert row["realized"] == row["unrealized"] == 497.5
    assert sum(r["equity"] for r in ledger.close_summary(state)["rows"].values()) == 100995.
