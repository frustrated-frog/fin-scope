from datetime import date
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_allocation as allocation, cross_targets
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.python_runtime import PythonStrategy


def account():
    book = new_book(10000)
    book.update(cash=5000, positions={"B": dict(price=10., cost=5000, lots=[["2026-12-01", 500]])})
    return book


def weights(book, **config):
    plan = allocation.RankedTargets(ranked=["A", "B"], slots=1, exposure=.5, **config)
    return allocation.targets(plan, book, {"A": 10., "B": 10.}, None, "2026-12-02")[0]


def test_optional_buffer_holding_period_and_after_cost_switch():
    book = account()
    assert weights(book) == {"A": .5}
    assert weights(book, minimumHold=2) == {"B": .5}
    assert weights(book, rankBuffer=1) == {"B": .5}
    assert weights(book, expectedReturns={"A": .011, "B": .01}) == {"B": .5}
    assert weights(book, expectedReturns={"A": .03, "B": .01}) == {"A": .5}
    empty = allocation.RankedTargets(ranked=[], slots=1, exposure=1., minimumHold=10)
    assert allocation.targets(empty, book, {}, None, "2026-12-02")[0] == {}


def test_only_eligible_alternatives_use_pooled_budget_and_fees():
    book = new_book(10000)
    plan = allocation.RankedTargets(ranked=["688001", "A", "B", "C"], slots=2, exposure=1., maxWeight=.65)
    quotes = {"688001": 70., "A": 60., "B": 40., "C": 38.}
    target, policy = allocation.targets(plan, book, quotes, None, "2026-12-02")
    assert target == {"A": .5, "C": .5}
    book["crossAllocation"] = policy
    _, lots = cross_targets.allocations(book, target, quotes)
    assert lots == {"A": 100, "C": 100}
    # A gap must not round A up past its per-name cap.
    assert cross_targets.allocations(book, target, {"A": 66., "C": 38.})[1]["A"] == 0
    assert allocation.targets(plan, book, {}, None, "2026-12-02")[0] is None


def test_holding_band_does_not_force_small_changes_or_exceed_budget():
    book = account()
    book["positions"]["B"]["price"] = 9.9
    plan = allocation.RankedTargets(ranked=["A", "B"], slots=2, exposure=1., rebalanceBand=.02)
    result = allocation.targets(plan, book, {"A": 10., "B": 9.9}, None, "2026-12-02")[0]
    assert result == {"A": .5, "B": .495}


@pytest.mark.parametrize("method", ["MIN_VARIANCE", "RISK_PARITY"])
def test_horizon_uses_aligned_trailing_periods_and_skips_gaps(method):
    dates = [date(2026, 7, 1)]
    for _ in range(61):
        dates.append(next_session(dates[-1]))
    days = list(map(str, dates))
    prices = {d: {"A": 10 + .01 * (i % 7), "B": 10 + .08 * (i % 3)} for i, d in enumerate(days)}
    def close(d, c):
        assert d <= days[-2]
        return prices[d][c]
    panel = SimpleNamespace(index=dict.fromkeys(days, 100.), close=close)
    book = new_book(10000)
    plan = allocation.RankedTargets(ranked=["A", "B"], slots=2, exposure=.9, maxWeight=.7,
                                    allocation=method, horizon=5)
    target, summary = allocation.targets(plan, book, prices[days[-2]], panel, days[-2])
    assert summary["intervals"] == 12 and summary["through"] == days[-2]
    assert target["B"] < target["A"] <= .70000001
    assert sum(target.values()) == pytest.approx(.9)
    prices[days[13]]["A"] = None
    target, summary = allocation.targets(plan, book, prices[days[-2]], panel, days[-2])
    assert target == {"A": .45, "B": .45} and summary["method"] == "EQUAL"


@pytest.mark.parametrize("ranked", [["A", "A"], ["B"]])
def test_universe_is_not_bypassed_by_ranked_protocol(ranked):
    runtime = SimpleNamespace(exchange=lambda ctx: {"result": dict(ranked=ranked, exposure=.9, slots=1)})
    with pytest.raises(ValueError):
        PythonStrategy.decide_cross_section(runtime, {"A": {}}, "2026-12-02", capital=10000, portfolio={})
