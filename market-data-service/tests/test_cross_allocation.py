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


def sizing_inputs(**options):
    dates = [date(2026, 7, 1)]
    for _ in range(21):
        dates.append(next_session(dates[-1]))
    days = list(map(str, dates))

    def close(d, code):
        assert d < days[-1]
        return 20 + (1 if code == "B" else .01) * (days.index(d) % 2)

    panel = SimpleNamespace(index={d: 110 - i for i, d in enumerate(days)}, close=close)
    plan = allocation.RankedTargets(ranked=["A"], exposure=.8, slots=1, **options)
    return panel, days, plan


def test_dynamic_budget_market_held_risk_gaps_and_no_future_prices():
    policy = dict(annualVolatility=.25, weakMarketScale=.75, incompleteScale=.35)
    panel, days, plan = sizing_inputs(exposurePolicy=policy)
    panel.index[days[-1]] = 20000

    def size(held):
        return allocation.size_exposure(plan, {"A": .8}, held, 10000., panel, days[-2])

    target, detail = size({})
    assert detail["binding"] == "MARKET" and target["A"] == pytest.approx(.6)
    assert detail["indexReturn20"] == pytest.approx(90 / 110 - 1)
    held = {"B": dict(weight=.9, stale=False)}
    smaller, risk = size(held)
    assert risk["binding"] == "HELD" and 0 < smaller["A"] < target["A"]
    assert risk["heldVolatility"] * risk["scale"] == pytest.approx(.25)
    held["B"]["stale"] = True
    assert size(held)[1]["binding"] == "INCOMPLETE"
    del panel.index[days[3]]
    assert size({})[0]["A"] == pytest.approx(.28)


def test_cost_adjusted_forecast_applies_only_when_explicitly_requested():
    policy = dict(annualVolatility=.25, weakMarketScale=.75, incompleteScale=.35, fullNetEdge=.02)
    with pytest.raises(ValueError, match="预期收益"):
        sizing_inputs(exposurePolicy=policy)
    panel, days, plan = sizing_inputs(exposurePolicy=policy, expectedReturns={"A": .001})
    target, detail = allocation.size_exposure(plan, {"A": .8}, {}, 10000., panel, days[-2])
    assert target == {} and detail["binding"] == "EDGE" and detail["netEdge"] < 0
    assert detail["netEdge"] == pytest.approx(.001 - allocation.switch_cost(8000.) / 8000.)


def test_dynamic_target_is_identical_in_forward_and_replay_and_opt_in():
    from datetime import datetime
    from finscope_market_data.paper import cross_live
    from finscope_market_data.paper.engine import SHANGHAI

    policy = dict(annualVolatility=.25, weakMarketScale=.75, incompleteScale=.35)
    panel, days, plan = sizing_inputs(exposurePolicy=policy)
    end = datetime.fromisoformat(days[-2]).replace(hour=15, tzinfo=SHANGHAI)
    raw = {"A": SimpleNamespace(close=10.)}
    runtime = SimpleNamespace(decide_cross_section=lambda *a, **kw: plan)
    book = new_book(10000)
    replay = cross_live.decide_portfolio(book, {"A": {}}, days[-2], runtime, 10000, end, False, raw, panel)
    assert cross_live.prepare_orders(book, {"A": {}}, raw, days[-2], date.fromisoformat(days[-1]), runtime,
                                     10000, lambda: end, end, target_aware=True, portfolio_aware=True, panel=panel)
    assert replay == (book["crossTargets"], book["crossAllocation"])
    assert replay[1]["sizing"]["binding"] == "MARKET"
    assert cross_targets.allocations(book, book["crossTargets"], {"A": 10.})[1]["A"] == 600
    plan = plan.model_copy(update={"exposurePolicy": None})
    result, summary = cross_live.decide_portfolio(book, {"A": {}}, days[-2], runtime, 10000, end, False, raw, panel)
    assert result == {"A": .8} and "sizing" not in summary
