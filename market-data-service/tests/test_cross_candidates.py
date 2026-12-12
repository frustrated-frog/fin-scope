from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_candidates, cross_live
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_timing import Regime
from finscope_market_data.paper.engine import new_book


def decision(name, rows, control=False, held=None, prices=None):
    # Exercise only repository-owned deterministic functions. User programs run in Docker.
    ctx = dict(rows=rows, control=control, positionDetails=held or {}, equity=10000,
               rawCloses=prices or dict.fromkeys(rows, 20.))
    function = getattr(cross_candidates, "_" + name)
    return RankedTargets.model_validate(function(ctx)).ranked


def test_leader_requires_other_members_and_one_slot_per_sector():
    def sector(changes):
        return {str(i): dict(industry="机械", relative_momentum_20=v, momentum_60=.15,
                             return_1=.01, volatility_20=.025) for i, v in enumerate(changes)}
    few = sector([.3, .2, .1, .1, .1])
    assert decision("leader", few) == []
    narrow = sector([.3, .01, .01, .01, .01, .01])
    assert decision("leader", narrow) == []
    assert decision("leader", narrow, control=True) == ["0"]
    assert decision("leader", sector([.3, .2, .15, .1, .1, .1])) == ["0"]


def test_before_confirmation_and_real_lot_limits():
    def row(today):
        return dict(momentum_60=.3, momentum_5=.95 * (1 + today) - 1, return_1=today,
                    amount_ratio_20=.9, volatility_20=.02)
    rows = {"600001": row(-.01), "600002": row(.03), "688001": row(.03)}
    assert decision("recovery", rows) == ["600002"]
    assert decision("recovery", rows, control=True) == ["600001", "600002"]
    assert not decision("recovery", rows, prices={"600002": 30.})
    held = {"600002": dict(stale=False, averageCost=22., price=20., holdingCalendarDays=2)}
    assert not decision("recovery", rows, held=held)


def test_disclosure_uses_effective_age_and_profitable_growth_only():
    def row(age, profit, sales):
        return dict(filing_age=age, earnings_yoy=profit, revenue=sales, pe=12, roe=.12, momentum_5=.02)
    rows = {"A": row(0, .3, .1), "B": row(14, .2, .2), "C": row(-1, .8, .5),
            "D": row(15, 1., .5), "E": row(2, None, .5)}
    assert decision("disclosure", rows) == ["A", "B"]
    assert decision("disclosure", rows, control=True) == ["B", "A"]
    held = {"X": dict(stale=False, averageCost=10., price=10., holdingCalendarDays=28)}
    assert decision("disclosure", {}, held=held) == []


@pytest.mark.parametrize("rebound,opt_in,target", [(False, True, .225), (True, True, .3), (False, False, .3)])
def test_buffer_applies_after_selection_and_uses_full_market(monkeypatch, rebound, opt_in, target):
    market = {"A": {}, "B": {}}

    def environment(panel, day, rows):
        assert rows is market
        return SimpleNamespace(regime=Regime.WEAK, rebound=rebound)

    monkeypatch.setattr(cross_live, "environment", environment)
    panel = SimpleNamespace(rows=lambda day: market)
    strategy = SimpleNamespace(decide_cross_section=lambda *args, **kw: RankedTargets(
        ranked=["A"], slots=1, exposure=.3, bufferWeakAdditions=opt_in))
    weights, policy = cross_live.decide_portfolio(
        new_book(10000), {"A": {}}, "2026-12-11", strategy, 10000, datetime(2026, 12, 11, 15), False,
        {"A": SimpleNamespace(close=10.)}, panel)
    assert weights["A"] == pytest.approx(target)
    assert ("marginalBudget" in policy) == opt_in
