from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from finscope_market_data.paper import managed_portfolio as portfolios
from finscope_market_data.paper.desk_replay import StudyQuery
from finscope_market_data.paper.classic_recipe import Recipe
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


def member_rules(codes):
    rule = SimpleNamespace(recipe=Recipe(family="TREND"), capitalPolicy=None, image="frozen", code="frozen")
    return {"1": rule, "2": rule}, {"COHORT": [dict(at="2026-01-02T09:00:00+08:00", codes=codes)]}


@pytest.mark.parametrize("method", ["TWAP", "Immediate", "POV", "VWAP"])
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
    rules, timelines = member_rules(["A"])
    await portfolios.live_tick(lab, row, {"A": [bar]}, now, timelines, rules)
    (row2,) = portfolios.running(lab)
    assert row2[-1]["book"]["fills"] == 1 and row2[-1]["owners"]["A"] == {
        "1": 120,
        "2": 80,
    }
    await portfolios.live_tick(lab, row, {"A": [bar]}, now, timelines, rules)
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


@pytest.mark.asyncio
@pytest.mark.parametrize("investment", [False, True])
async def test_close_handoff_from_live_member_intents_to_next_session_fill(
    tmp_path, monkeypatch, investment
):
    """The normal close adapter must generate the same order as the historical adapter."""
    from types import SimpleNamespace

    lab = PaperLab(tmp_path / "paper.db", None)
    source = frozen(1)
    p = spec(investment={"objective":"TWO_PERIOD","forecast":{"model":"SHRUNK"}}, capitalPolicy={"method":"EQUAL"}) if investment else spec()
    end = datetime.fromisoformat("2026-10-28T15:00:00+08:00")
    opening = datetime.fromisoformat("2026-10-29T09:35:00+08:00")
    pid = 1
    state = initial(p)
    started = "2026-10-28T09:00:00+08:00"
    state["eligibleAfter"] = started
    pool = ["A", "B"]
    with lab.db() as db:
        db.execute(
            "INSERT INTO portfolio_policy(id,definition,created) VALUES(?,?,?)",
            (pid, portfolios.encode(p.model_dump()), started),
        )
        db.execute(
            "INSERT INTO portfolio_account(id,state,lifecycle,started,status) VALUES(?,?,'RUNNING',?,'')",
            (pid, portfolios.encode(state), started),
        )
    def archive(c, cutoff, *, since):
        return [
            SimpleNamespace(
                **vars(bars[c]),
                ended_at=datetime.fromisoformat(at).replace(tzinfo=None),
            )
            for at, bars in source["frames"].items()
            if datetime.fromisoformat(at).replace(tzinfo=None) <= cutoff
        ]

    monkeypatch.setattr(lab.datasets, "bars", archive)
    monkeypatch.setattr(lab, "action_events", AsyncMock(return_value=[]))

    async def verify(h, *_):
        return h

    monkeypatch.setattr(lab, "forward_actions", verify)
    rules, timelines = member_rules(pool)
    formed = end.replace(hour=14, minute=45)

    class FrozenStrategy:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def decide(self, history, book, observed, equity):
            assert equity == (p.policy.capital / 2 if investment else p.policy.capital) and book["selectionBase"] == pool
            assert set(history) == set(pool)
            book["strategyState"] = dict(selection=dict(at=observed.isoformat(), targets={"A": 0.4, "B": 0.3}))

    monkeypatch.setattr(portfolios.portfolio_signals, "PythonStrategy", FrozenStrategy)
    monkeypatch.setattr(lab.features, "attach", AsyncMock(side_effect=lambda c, h, *a, **kw: h))
    for at in (formed, end, opening):
        data = {
            c: [SimpleNamespace(**vars(b), observed_at=at)]
            for c, b in source["frames"][at.isoformat()].items()
        }
        await portfolios.live_tick(
            lab, portfolios.running(lab)[0], data, at + portfolios.timedelta(seconds=10), timelines, rules
        )
        snap = portfolios.read(lab, pid)["account"]
        if at == formed:
            assert snap["snapshot"]["memberIntents"]["1"]["at"] == formed.isoformat()
        elif at == end:
            assert snap["snapshot"]["orders"] and not snap["snapshot"]["fills"]
            assert len(snap["curve"]) == 1
            if investment:
                assert len(snap["snapshot"]["risk"]["stages"]) == 2
                assert snap["snapshot"]["risk"]["forecast"]["model"] == "SHRUNK"
        else:
            assert (
                snap["snapshot"]["fills"] == 2
                and snap["snapshot"]["cash"] < p.policy.capital
            )
            with lab.db() as db:
                assert (
                    db.execute("SELECT count(*) FROM portfolio_fill").fetchone()[0] == 2
                )


def test_dated_risk_trial_uses_archived_book_and_never_changes_orders(
    tmp_path, monkeypatch
):
    lab = PaperLab(tmp_path / "paper.db", None)
    p = spec()
    sources = [frozen(1), frozen(2)]
    monkeypatch.setattr(
        portfolios.desk_replay.walk_forward, "source", lambda *args: None
    )
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: sources[v - 1])
    pid = portfolios.save(lab, p, datetime.now())["id"]
    baseline = portfolios.backtest(lab, pid)
    point = baseline["history"]["curve"][-2]
    assert point["decisionReady"] and "decisionInput" not in point
    query = portfolios.RiskTrial(source="history", day=point["day"])
    original = portfolios.risk_trial(lab, pid, query)
    altered = portfolios.risk_trial(
        lab, pid, query.model_copy(update={"industryCap": 0.05})
    )
    assert altered["baseline"]["targets"] == original["targets"]
    assert altered["cash"] > original["cash"] and altered["trial"]
    assert sum(r["weight"] for r in altered["targets"].values()) <= 0.05000001
    assert any("行业上限" in r["reasons"] for r in altered["targets"].values())
    assert (
        altered["trades"] == original["trades"]
        and original["nextClose"]["risk"]["vol"] >= 0
    )
    assert portfolios.read(lab, pid) == baseline
    with pytest.raises(ValueError, match="没有组合收盘记录"):
        portfolios.risk_trial(
            lab, pid, portfolios.RiskTrial(source="account", day=point["day"])
        )


@pytest.mark.parametrize("continuous", [True, False])
def test_named_industry_cap_constrains_only_that_sector_in_both_allocators(continuous):
    from finscope_market_data.paper.managed_decision import decide

    p = spec(continuous=continuous)
    p.policy.industryCap = 0.8
    p.policy.industryCaps = {"电子": 0.05}
    rows = {
        c: dict(price=10, shares=0, sellable=0, stale=False, dailyVolume=1_000_000)
        for c in "AB"
    }
    ctx = dict(
        day="2026-10-28",
        equity=100000,
        cash=100000,
        raw={"A": 0.3, "B": 0.3},
        rows=rows,
        sectors={"A": "电子", "B": "银行"},
        tilt={"A": 0, "B": 0},
        covariance={"A": {"A": 0.0001, "B": 0}, "B": {"A": 0, "B": 0.0001}},
        model={"used": "SHRINK_V1"},
    )
    targets = decide(ctx, p)["targets"]
    assert targets["A"]["weight"] <= 0.05 + 1e-8
    assert targets["A"]["shares"] <= 500
    assert "电子专项上限" in targets["A"]["reasons"]
    assert targets["B"]["weight"] > 0.28


def test_failed_sale_prevents_new_sector_risk_and_keeps_exit_order():
    from finscope_market_data.paper.managed_engine import advance
    p = spec()
    p.policy.industryCap = 0.50
    state = initial(p)
    plan = "2026-10-12T15:00:00+08:00"
    state["book"].update(cash=50000, positions={"A": dict(lots=[["2026-10-09", 5000]], cost=50000)})
    state.update(marks={"A": 10, "B": 10}, owners={"A": {"1": 5000}}, planAt=plan,
                 orderRisk=dict(covariance={"A": {"A": .0001, "B": 0}, "B": {"A": 0, "B": .0001}},
                                tilt={"A": 0, "B": 0}, sectors={"A": "电子", "B": "电子"}))
    state["orders"] = [dict(code=c, planAt=plan, side=side, done=0, quantity=2000, budgets={"1": 1})
                       for c, side in [("A", "SELL"), ("B", "BUY")]]
    def bar(high):
        return SimpleNamespace(open=10, close=10, low=10, high=high, volume=100000, estimated=False, actions=[])
    assert not advance(state, p, "2026-10-13T09:35:00+08:00", {"A": bar(10), "B": bar(11)})
    assert state["orders"][1]["children"][0]["reason"] == "买入将增加超预算的行业权重"
    fills = advance(state, p, "2026-10-13T09:40:00+08:00", {"A": bar(11), "B": bar(11)})
    assert [f["side"] for f in fills] == ["SELL", "BUY"]


def test_order_journal_keeps_history_and_guards_live_amendments(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from finscope_market_data.paper import portfolio_orders as journal
    lab = PaperLab(tmp_path / "db", None)
    sources = [frozen(1), frozen(2)]
    monkeypatch.setattr(portfolios.desk_replay.walk_forward, "source", lambda *args: None)
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: sources[v - 1])
    now = datetime.fromisoformat("2026-11-02T15:00:00+08:00")
    pid = portfolios.save(lab, spec(execution="VWAP"), now)["id"]
    portfolios.backtest(lab, pid)
    dates = journal.read(lab, pid, journal.OrderQuery(source="history"))["days"]
    assert len(dates) > 1
    old = journal.read(lab, pid, journal.OrderQuery(source="history", day=dates[-1]))
    assert all(sum(c["filled"] for c in o["children"]) == o["done"] for o in old["orders"])
    assert any(o["done"] and o["sources"] for o in old["orders"])
    portfolios.control(lab, pid, "start", now)
    state = portfolios.running(lab)[0][-1]
    state["orders"] = [dict(code="A", side="BUY", planAt=now.isoformat(), quantity=600, done=100, children=[])]
    with lab.db() as db:
        db.execute("UPDATE portfolio_account SET state=? WHERE id=?", (portfolios.encode(state), pid))
    change = journal.Amendment(planAt=now, code="A", done=100, quantity=600, remaining=200)
    order = journal.amend(lab, pid, change, now)["orders"][0]
    assert order["quantityAtApproval"] == 600 and order["quantity"] == 300
    with pytest.raises(HTTPException) as stale:
        journal.amend(lab, pid, change, now)
    assert stale.value.status_code == 409
    changed = change.model_copy(update={"quantity": 300, "remaining": 0})
    canceled = journal.amend(lab, pid, changed, now)["orders"][0]
    assert canceled["status"] == "已撤销" and len(canceled["amendments"]) == 2
    assert not portfolios.running(lab)[0][-1]["orders"]
    assert journal.read(lab, pid, journal.OrderQuery(source="history", day=dates[-1])) == old


def test_ai_member_uses_only_next_bar_open_for_remaining_return():
    from datetime import timedelta
    from finscope_market_data.paper import portfolio_signals
    from finscope_market_data.paper.allocation_options import remaining_return

    formed = datetime.fromisoformat("2026-11-25T09:35:00+08:00")
    entry = formed + timedelta(minutes=5)
    decision = formed.replace(hour=10, minute=15)
    signal = dict(id="cohort/A", at=formed.isoformat(), expectedReturn=.03, formationPrice=10)
    memory = dict(dailyAlpha=dict(at=formed.isoformat(), signals={"A": signal}))
    rule = SimpleNamespace(recipe=Recipe(family="AI_TREND", period="1d"))
    state = dict(book={"positions": {}}, marks={}, memberMemory={"17": memory})
    def bar(at, price, estimated=False):
        return SimpleNamespace(observed_at=at, volume=1000, high=price+.1, low=price-.1,
                               open=price, estimated_volume=estimated)
    def run(at, bars):
        portfolio_signals.produce(None, "17", rule, None, {"A": bars}, state, at, None)
        return memory.get("dailyAlphaReferences", {})
    assert not run(formed, [bar(entry, 11)])
    assert not run(entry, [bar(entry, 11, True)])
    assert not run(decision, [bar(decision, 12)])
    refs = run(decision, [bar(entry, 11), bar(decision, 12)])
    assert remaining_return(signal, 12, refs, decision) == pytest.approx(11 * 1.03 / 12 - 1)
    assert run(decision, [bar(entry, 15)]) == {"cohort/A": 11}


def test_exit_without_other_member_signal_survives_t1_and_partial_fill():
    from finscope_market_data.paper.managed_engine import advance, make_plan
    p = spec(slots=1)
    state = initial(p)
    state["book"].update(cash=97000, positions={"A":dict(lots=[["2026-10-12",300]],cost=3000)})
    state.update(owners={"A":{"1":200,"2":100}}, marks={"A":10}, memberExits={"1":["A"]})
    at = "2026-10-12T14:55:00+08:00"
    assert "等待" in make_plan(state,p,at,set(),{},{},{},None,{})
    bars = {"A":SimpleNamespace(open=10,close=10,high=11,low=9,volume=2000,estimated=False,actions=[])}
    assert not advance(state,p,"2026-10-12T15:00:00+08:00",bars)
    state["memberExits"] = {}
    assert not advance(state,p,"2026-10-13T09:35:00+08:00",{})
    for clock in ("09:40","09:45"):
        fills = advance(state,p,f"2026-10-13T{clock}:00+08:00",bars)
        assert fills[0]["quantity"] == 100
    assert state["owners"]["A"] == {"1":0,"2":100}
    assert not state["orders"]


def test_rules_reselect_from_member_cash_instead_of_archived_targets(tmp_path, monkeypatch):
    from contextlib import nullcontext
    lab = SimpleNamespace(path=tmp_path/"book.db")
    rules, _ = member_rules(["A","B"])
    def streams(lab, sources):
        return {str(s["version"]): (rules[str(s["version"])], s["history"]["universeTimeline"],
                ((datetime.fromisoformat(t), {c:[b] for c,b in bars.items()}) for t,bars in s["frames"].items()))
                for s in sources}
    def select(history, book, at, equity):
        code = "A" if equity < 50000 else "B"
        book["strategyState"] = {"selection":dict(at=at.isoformat(), targets={code:.4})}
    monkeypatch.setattr(portfolios.desk_replay, "load", lambda _, v: frozen(v))
    monkeypatch.setattr(portfolios, "rule_inputs", streams)
    monkeypatch.setattr(portfolios.portfolio_signals, "PythonStrategy",
                        lambda *a, **kw: nullcontext(SimpleNamespace(decide=select)))
    result = portfolios.replay(lab, spec(historyMode="RULES", capitalPolicy={"members":{"1":.3,"2":.7}}))
    assert result["trades"]
    assert all(set(t["sources"]) == ({"1"} if t["code"] == "A" else {"2"}) for t in result["trades"])
