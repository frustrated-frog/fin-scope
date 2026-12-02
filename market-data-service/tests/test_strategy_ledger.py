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


@pytest.mark.parametrize("method", ["FIXED", "EQUAL", "MIN_VARIANCE", "RISK_PARITY", "UTILITY", "DYNAMIC_BUDGET", "CAPACITY"])
def test_capital_policy_respects_cycle_capacity_and_conserves_units(method):
    from finscope_market_data.paper.strategy_capital import close_allocation, look_through
    from finscope_market_data.paper.portfolio_evaluation import SLOTS
    from finscope_market_data.forecast.trading_calendar import next_session
    from datetime import date
    policy = spec(capitalPolicy=dict(method=method, cycle="MONTHLY", window=5, reserve=.1, capacities={"1": 30000}))
    state = initial(policy)
    ledger.open_ledger(state, {"1": .45, "2": .45, "reserve": .1})
    state["signals"] = {"1":{"A":.5}, "2":{"B":.5}}
    state["marks"] = {"A":10., "B":20.}
    volumes = {c: {"2026-11-02":[50000]*len(SLOTS)} for c in "AB"}
    state["owners"] = {"A":{"1":100},"B":{"2":100}}
    day = date(2026,11,2)
    for i in range(10):
        state["marks"]["A"] += (-1)**i*.3+.1
        state["marks"]["B"] += (i%3-1)*.4
        close_allocation(state, policy, str(day)+"T15:00", volumes)
        look_through(state, {"A":{"A":.0003,"B":.0001},"B":{"A":.0001,"B":.0005}}, 100000)
        day = next_session(day)
    weights = state["capitalWeights"]
    assert state["capitalAt"] < str(day)
    assert weights["1"] <= .3001 and sum(weights.values()) == pytest.approx(1)
    event = state["capitalDecision"]
    assert not event["updated"] and sum(event["risk"]) == pytest.approx(1)
    assert sum(event["stockRisk"]) == pytest.approx(1)
    assert sum(row["flow"] for row in state["sleeves"].values()) == pytest.approx(100000)


@pytest.mark.parametrize("objective", ["MIN_VARIANCE","MAX_SHARPE","MAX_UTILITY","ROBUST_UTILITY","TWO_PERIOD"])
def test_saved_mandate_solves_with_dated_returns_and_selected_covariance(objective):
    from finscope_market_data.paper.investment_mandate import optimize
    q = spec(investment=dict(objective=objective, costs="IMPACT")).model_copy()
    ctx = dict(raw={"A":.3,"B":.25}, forecast=dict(annual={"A":.05,"B":.12}, samples=40),
               covariance={"A":{"A":.0001,"B":0.},"B":{"A":0.,"B":.0004}},
               sectors={"A":"X","B":"Y"}, tilt={"A":.3,"B":-.3}, equity=100000,
               rows={k:dict(price=10,dailyVolume=1000000) for k in "AB"})
    weights, stages = optimize(ctx, q, ctx["raw"], {"A":.2,"B":.2})
    assert max(weights.values()) <= q.policy.stockCap+1e-7
    assert sum(weights.values()) == pytest.approx(.55)
    assert len(stages) == (2 if objective == "TWO_PERIOD" else 1)


def test_replay_reconciles_the_entire_signal_capital_risk_execution_chain(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from finscope_market_data.paper import managed_portfolio as portfolios
    from test_portfolio_plan import frozen
    sources = [frozen(1), frozen(2)]
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: sources[v-1])
    result = portfolios.replay(SimpleNamespace(path=tmp_path/"paper.db"), spec(capitalPolicy=dict(method="EQUAL")))
    assert result["trades"]
    for point in result["curve"]:
        data = point["performance"]
        assert data["net"] == pytest.approx(point["equity"]-100000, abs=.02)
        assert data["reconcile"] == 0
        assert sum(data["style"].values()) == pytest.approx(data["net"], abs=.01)
        sectors = sum(sum(r.values()) for r in data["industry"].values())
        assert sectors+data["industryBenchmark"]+data["industryResidual"]+data["industryUncovered"] == pytest.approx(data["net"],abs=.01)


def test_event_beta_uses_only_observations_before_window_and_daily_backfill_checks_interior():
    from types import SimpleNamespace
    from datetime import date, timedelta
    from finscope_market_data.market_event_study import fit_market_model
    from finscope_market_data.research_price_coverage import required_days
    days = [str(date(2026,9,1)+timedelta(days=i)) for i in range(75)]
    market = {d:(i%7-3)*.001 for i,d in enumerate(days)}
    stock = {d:(.002+1.8*x if d < days[-5] else 10.) for d,x in market.items()}
    fit = fit_market_model(SimpleNamespace(returns={"M":market,"A":stock},benchmark="M"),"A",days[-5])
    assert fit["alpha"] == pytest.approx(.002) and fit["beta"] == pytest.approx(1.8)
    expected = required_days("2026-09-01","2026-12-01")
    assert "2026-09-15" in expected and len([d for d in expected if d < "2026-09-01"]) == 60


def test_investment_forecast_optimizes_real_frozen_strategy_targets_before_fill(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from finscope_market_data.paper import managed_portfolio as portfolios
    from test_portfolio_plan import frozen
    sources = [frozen(1), frozen(2)]
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: sources[v-1])
    policy = spec(investment=dict(forecast={"model":"SHRUNK","horizon":21}, objective="TWO_PERIOD",
                                  stockCycle="WEEKLY", costs="IMPACT"), capitalPolicy={"method":"EQUAL"})
    result = portfolios.replay(SimpleNamespace(path=tmp_path/"paper.db"), policy)
    assert result["trades"]
    prices = [p["decisionInput"]["forecast"] for p in result["curve"] if p["decisionReady"]]
    assert any(p.get("annual") and p["samples"] == policy.policy.riskDays for p in prices)
    assert result["snapshot"]["risk"]["objective"] == "TWO_PERIOD"
    assert len(result["snapshot"]["risk"]["stages"]) == 2


def test_deferred_capital_transfer_settles_only_available_cash():
    state = initial(spec())
    ledger.open_ledger(state, {"1":.5, "2":.5})
    ledger.trade(state, "1", "A", 0, 5000, 50000., 0.)
    state["owners"]["A"] = {"1":5000}
    state["marks"]["A"] = 10.
    state["capitalWeights"] = {"1":.3, "2":.7}
    ledger.settle_budgets(state, "day1")
    assert state["pendingCapital"]
    ledger.trade(state, "1", "A", 5000, -2500, 25000., 0.)
    state["owners"]["A"]["1"] = 2500
    ledger.settle_budgets(state, "day2")
    assert not state["pendingCapital"]
    assert ledger.valuation(state,"2")["equity"] == 70000.
    assert ledger.valuation(state,"2")["nav"] == 1


def test_gross_nav_excludes_cash_added_before_a_profitable_holding_period():
    state = initial(spec())
    ledger.open_ledger(state, {"1":.5,"2":.5})
    ledger.transfer(state,"2","1",25000,"opening")
    ledger.trade(state,"1","A",0,5000,50000,5)
    state["owners"]["A"] = {"1":5000}
    state["marks"]["A"] = 11.
    sleeve = ledger.valuation(state,"1")
    assert sleeve["grossNav"] == pytest.approx(80000/75000)
    assert sleeve["profit"] == 4995.
    assert sleeve["nav"] == pytest.approx(79995/75000)


def test_approval_respects_budget_capacity_cash_and_reserve():
    state = initial(spec())
    ledger.open_ledger(state, {"1": .3, "2": .6, "reserve": .1})
    def buy(n):
        return ledger.approve_purchase(state, {}, 100000, 10, 5, {"1": n})
    assert "预算" in buy(5000)
    assert buy(2900) is None
    state["capitalDecision"] = {"capacities": {"1": 15000}}
    assert "容量" in buy(2000)
    state["sleeves"]["1"]["cash"] = 1000
    assert "现金" in buy(100)
    state["book"]["cash"] = 10500
    assert "预留" in buy(100)
