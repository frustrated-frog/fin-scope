from datetime import date, timedelta
import json
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import allocation_view
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.portfolio_allocation import AllocationPolicy, AllocationUnavailable, allocate


# Mutually orthogonal columns give closed-form solutions independently of the solver.
sample = np.tile(np.array([[-1, -1, 1], [-1, 1, -1], [1, -1, -1], [1, 1, 1]]), (8, 1))
returns = sample * [0.01, 0.02, 0.03] + [0.0005, 0.001, 0.0015]
current = [0.4, 0.3, 0.2]
sectors = ["甲", "甲", "乙"]


def solve(**kw):
    return allocate(returns, current, [1, 1, 1], sectors, AllocationPolicy(**kw))


def test_minimum_frontier_sharpe_and_budget_match_closed_form():
    minimum = solve()["target"]
    expected = 1 / np.var(returns, axis=0)
    assert minimum["weights"] == pytest.approx(expected / sum(expected), abs=1e-6)
    report = solve(method="TARGET_RETURN", targetReturn=0.28)
    assert report["target"]["annualReturn"] == pytest.approx(.28)
    frontier = report["frontier"]
    assert len(frontier) == 13
    assert all(b["annualVol"] >= a["annualVol"] - 1e-8 and b["annualReturn"] > a["annualReturn"]
               for a, b in zip(frontier, frontier[1:]))
    for method in ("RISK_BUDGET", "MAX_SHARPE"):
        target = solve(method=method)["target"]
        ideal = 1 / np.std(returns, axis=0)
        assert target["weights"] == pytest.approx(ideal / sum(ideal), abs=2e-6)
    custom = allocate(returns, current, [1, 2, 3], sectors, AllocationPolicy(method="RISK_BUDGET"))
    assert custom["target"]["riskShares"] == pytest.approx([1/6, 2/6, 3/6], abs=1e-6)


def test_sector_cash_turnover_cost_and_unavailable_reasons():
    report = solve(cash=.1, cap=.6, sectorCap=.55, costBps=10)
    w = np.array(report["target"]["weights"])
    assert w.sum() == pytest.approx(.9)
    assert sum(w[:2]) == pytest.approx(.55)
    assert {"kind":"SECTOR", "sector":"甲"} in report["active"]
    gross = sum(abs(w-current))
    assert report["target"]["cost"] == pytest.approx(gross * .001)
    assert report["target"]["turnover"] == pytest.approx(gross / 2)
    assert solve(cash=.1, maxTurnover=0)["target"]["weights"] == pytest.approx(current)
    for kwargs, hint in [({"cap":.2},"单项"),({"sectorCap":.3},"行业"),({"maxTurnover":0},"换手"),
                         ({"method":"TARGET_RETURN","targetReturn":1},"收益"),({"method":"MAX_SHARPE","riskFree":.25,"cap":.34},"超额")]:
        if hint == "超额":
            kwargs.update(cash=.5)
        with pytest.raises(AllocationUnavailable, match=hint):
            solve(**kwargs)


def test_flat_singular_and_cash_only_are_explicit():
    zero = np.zeros((25, 2))
    args = zero, [0, 0], [1, 1], [None, None]
    result = allocate(*args, AllocationPolicy(cash=1))
    assert result["target"]["cash"] == 1 and result["target"]["riskShares"] is None
    with pytest.raises(AllocationUnavailable, match="零波动"):
        allocate(*args, AllocationPolicy(method="RISK_BUDGET"))
    with pytest.raises(AllocationUnavailable, match="行业归属"):
        allocate(*args, AllocationPolicy(sectorCap=.7))
    same = np.column_stack([returns[:, 0]] * 3)
    result = allocate(same, current, [1]*3, sectors, AllocationPolicy())
    assert len(result["frontier"]) == 1


def test_sources_share_results_and_ignore_future_or_missing_observations(tmp_path):
    levels = np.ones((33, 3))
    levels[1:] = np.cumprod(1 + returns, axis=0)
    days = [date(2026, 3, 2)]
    for _ in returns:
        days.append(next_session(days[-1]))
    lab = PaperLab(tmp_path / "synthetic.db", None)
    stocks = [f"SH:60000{i}" for i in range(3)]
    bars = {}
    with lab.db() as db:
        for i, key in enumerate(stocks):
            points = [dict(at=f"{d}T15:00:00+08:00", equity=v) for d, v in zip(days, levels[:, i])]
            bars[key] = [SimpleNamespace(trade_date=str(d), close=v, adjustment="QFQ", is_complete=True, volume=10)
                         for d, v in zip(days, levels[:, i])]
            db.execute("INSERT INTO paper_version VALUES(?,?,?,?,?)", (i+1,key,"{}",json.dumps({"curve":points}),""))
            for point in points:
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i+1, point["at"], json.dumps(point)))
    lab.index_store = SimpleNamespace(daily_history_as_of=lambda key, end, limit: bars[key])
    def read(source, end, **inputs):
        keys = stocks if source == "STOCK" else ["1","2","3"]
        query = allocation_view.AllocationQuery(source=source, asOf=end, days=90,
            assets=[dict(key=k,current=w) for k,w in zip(keys,current)], **({"policy": {}} | inputs))
        return allocation_view.analyze(lab, query)
    result = read("STOCK", days[-2])
    assert result["state"] == "READY" and result["coverage"]["count"] == 31
    assert result["coverage"]["last"] == str(days[-2])
    for source in ("HISTORY", "FORWARD"):
        other = read(source, days[-2])
        assert other["target"]["weights"] == pytest.approx(result["target"]["weights"])
        assert other["coverage"]["count"] == 31
    for source, key in (("STOCK", stocks[0]), ("HISTORY", "1"), ("FORWARD", "1")):
        forecast = dict(model="BLACK_LITTERMAN", horizon=42, views=[dict(asset=key, periodReturn=.1, confidence=.8)])
        comparison = read(source, days[-2], forecast=forecast, policy=dict(method="MAX_UTILITY"))
        assert comparison["state"] == "READY"
        models = comparison["forecast"]["scenarios"]
        assert models["BLACK_LITTERMAN"]["target"] == comparison["target"]
        without_views = read(source, days[-2], forecast={**forecast, "views": []}, policy=dict(method="MAX_UTILITY"))
        assert models["BLACK_LITTERMAN"]["priorTarget"]["weights"] == pytest.approx(without_views["target"]["weights"])
        assert models["FACTOR"]["reason"] and models["SHRUNK"]["target"]
        assert comparison["coverage"]["factorDays"] == 0
        with pytest.raises(ValidationError):
            read(source, days[-2], forecast=dict(views=[dict(asset="outside", periodReturn=.02, confidence=.5)]))
    del bars[stocks[0]][5]
    assert read("STOCK", days[-2])["coverage"]["count"] == 29
    assert read("FORWARD", days[4])["state"] == "INSUFFICIENT_DATA"


def test_reject_duplicate_assets_and_impossible_reference():
    args = dict(source="STOCK",asOf=date.today()-timedelta(days=1),days=90,policy={})
    for keys, w in [(["SH:600001"]*2, .5), (["SH:600001","SH:600002"], .6)]:
        with pytest.raises(ValidationError):
            allocation_view.AllocationQuery(**args,assets=[dict(key=k,current=w) for k in keys])


def test_dominated_identical_risk_allocations_are_excluded():
    columns = np.column_stack([returns[:,0], returns[:,0] + .001])
    result = allocate(columns, [.5,.5], [1,1], [None,None], AllocationPolicy())
    assert result["target"]["weights"] == pytest.approx([0,1], abs=1e-7)
    assert len(result["frontier"]) == 1
