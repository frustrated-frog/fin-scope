from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from finscope_market_data.paper import managed_portfolio as portfolios
from finscope_market_data.paper.desk_replay import StudyQuery
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.managed_engine import PortfolioSpec, initial, distribute
from test_portfolio_plan import frozen


def spec(**options):
    return PortfolioSpec(
        name="组合",
        policy=StudyQuery(
            mode="portfolio", version=1, second=2, capital=100000, riskDays=5
        ),
        **options,
    )


@pytest.mark.parametrize("method", ["TWAP", "Immediate", "POV"])
def test_master_cash_fees_execution_and_no_duplicate_orders(
    tmp_path, monkeypatch, method
):
    sources = [frozen(1), frozen(2)]
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: sources[v - 1])
    result = portfolios.replay(
        SimpleNamespace(path=tmp_path / "paper.db"),
        spec(execution=method, continuous=True),
    )
    account = result["snapshot"]
    assert account["fills"] > 0 and account["fees"] > 0 and account["cash"] >= 0
    assert account["equity"] == pytest.approx(
        account["cash"] + sum(h["value"] for h in account["holdings"].values()),
        abs=0.02,
    )
    assert sum(account["sourceFees"].values()) == pytest.approx(account["fees"])
    for stock in account["holdings"].values():
        assert sum(stock["sources"].values()) == stock["shares"]
    assert all(t["at"][11:16] <= "10:00" for t in account["trades"])
    for t in account["trades"]:
        assert sum(s["quantity"] for s in t["sources"].values()) == t["quantity"]
        assert sum(s["fee"] for s in t["sources"].values()) == pytest.approx(t["fee"])


def test_persistence_backtest_before_start_and_resume(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "db", None)
    p = spec()
    now = datetime.fromisoformat("2026-11-03T14:00:00+08:00")
    monkeypatch.setattr(
        portfolios.desk_replay.walk_forward, "source", lambda *args: None
    )
    sources = [frozen(1), frozen(2)]
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: sources[v - 1])
    pid = portfolios.save(lab, p, now)["id"]
    assert portfolios.save(lab, p, now)["id"] == pid
    with pytest.raises(ValueError, match="先完成"):
        portfolios.control(lab, pid, "start", now)
    tested = portfolios.backtest(lab, pid)
    with pytest.raises(ValueError, match="#1"):
        portfolios.control(lab, pid, "start", now)
    with lab.db() as db:
        for v in (1, 2):
            db.execute(
                "INSERT INTO paper_account(id,started,book,revision,status) VALUES(?,?,?,0,'')",
                (v, now.isoformat(), "{}"),
            )
    started = portfolios.control(lab, pid, "start", now)
    assert started["history"] == tested["history"]
    assert (
        started["account"]["snapshot"]["cash"] == 100000
        and started["account"]["snapshot"]["fills"] == 0
    )
    assert portfolios.control(lab, pid, "start", now) == started
    assert (
        portfolios.control(lab, pid, "pause", now)["account"]["lifecycle"] == "PAUSED"
    )
    assert (
        portfolios.control(lab, pid, "start", now)["account"]["started"]
        == now.isoformat()
    )
    assert len(portfolios.running(lab)) == 1


@pytest.mark.asyncio
async def test_timer_places_single_net_fill_on_later_bar_and_atomic_retry(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", None)
    p = spec()
    state = initial(p)
    day = "2026-10-13"
    at = day + "T09:35:00+08:00"
    now = datetime.fromisoformat(day + "T09:35:10+08:00")
    started = "2026-10-12T11:00:00+08:00"
    state.update(eligibleAfter=started, planAt="2026-10-12T15:00:00+08:00")
    state["orders"] = [
        dict(
            code="A",
            side="BUY",
            quantity=200,
            done=0,
            budgets={"1": 0.3, "2": 0.2},
            planAt=state["planAt"],
        )
    ]
    with lab.db() as db:
        db.execute(
            "INSERT INTO portfolio_policy(id,definition,created) VALUES(1,?,?)",
            (portfolios.encode(p.model_dump()), started),
        )
        db.execute(
            "INSERT INTO portfolio_account(id,state,lifecycle,started,status) VALUES(1,?,'RUNNING',?,'')",
            (portfolios.encode(state), started),
        )
        for v in (1, 2):
            db.execute(
                "INSERT INTO paper_account(id,started,book,revision,status) VALUES(?,?,?,0,'')",
                (v, started, portfolios.encode(dict(last=at, selectionBase=["A"]))),
            )
    bar = SimpleNamespace(
        open=10.0,
        close=10.0,
        high=11.0,
        low=9.0,
        volume=10000,
        observed_at=datetime.fromisoformat(at),
    )

    async def passthrough(h, *args):
        return h

    lab.forward_actions = AsyncMock(side_effect=passthrough)
    (row,) = portfolios.running(lab)
    await portfolios.live_tick(lab, row, {"A": [bar]}, now)
    (row2,) = portfolios.running(lab)
    assert row2[-1]["book"]["fills"] == 1 and row2[-1]["owners"]["A"] == {
        "1": 120,
        "2": 80,
    }
    await portfolios.live_tick(lab, row, {"A": [bar]}, now)
    assert portfolios.running(lab)[0][-1]["book"] == row2[-1]["book"]
    assert distribute(1, {"1": 0.5, "2": 0.5}) == {"1": 1, "2": 0}


def test_cross_sleeves_without_exchange_fee_then_split_net_fill():
    from finscope_market_data.paper.managed_engine import (
        reconcile_ownership,
        record_fill,
    )

    state = initial(spec())
    state["owners"]["A"] = {"1": 200, "2": 0}
    desired = {"1": 100, "2": 300}
    assert reconcile_ownership(state["owners"]["A"], desired) == 100
    assert state["owners"]["A"] == {"1": 100, "2": 100}
    assert state["book"]["fills"] == 0 and state["book"]["fees"] == 0
    order = dict(code="A", done=0, sourceTargets=desired, side="BUY")
    trade = record_fill(state, order, dict(price=10, quantity=200, fee=5), "2026-11-27")
    assert trade["sources"] == {"2": {"quantity": 200, "fee": 5}}
    assert state["owners"]["A"] == desired


def test_historical_risk_exit_consumed_only_from_its_revision():
    source = frozen(1)
    at = sorted(source["frames"])
    originated, before, changed = at[5], at[7], at[8]
    source["history"]["decisions"] = [dict(at=originated, targets={"A": 0.4, "B": 0.3})]
    source["history"]["plans"] = [
        dict(
            at=originated,
            updated=at[20],
            legs={"A": dict(weight=0.4, target=0, riskReason="退出", riskAt=changed)},
        )
    ]
    exits = portfolios.desk_replay.risk_exits(source["history"])
    assert exits == {changed: {"A": originated}}
    q = spec().policy
    for when, w in [(before, 0.4), (changed, 0.0)]:
        sleeves, _ = portfolios.desk_replay.replay(
            [source], [q.capital], q, sleeves_at=when
        )
        assert sleeves[0]["weights"]["A"] == w
    del source["history"]["plans"][0]["legs"]["A"]["riskAt"]
    assert portfolios.desk_replay.risk_exits(source["history"]) == {
        at[20]: {"A": originated}
    }
