from datetime import datetime, timedelta
from types import SimpleNamespace

from finscope_market_data.paper import alpha
from finscope_market_data.paper.engine import SHANGHAI


def test_delayed_entry_uses_original_cohort_and_common_end_without_future_scores(monkeypatch):
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    codes = ["A", "B", "C"]
    panel = {c: [] for c in codes}
    for day in range(17):
        t = alpha.session_at(at, day)
        for k, c in enumerate(codes):
            for stamp in [t, t + timedelta(minutes=5)]:
                p = 10 * (1 + k / 100) ** day
                panel[c].append(SimpleNamespace(observed_at=stamp, open=p, high=p+1, low=p-1, close=p,
                                                volume=100, estimated_volume=False, dailyWindow=[], actionsVerified=True, actions=[]))
    monkeypatch.setattr(alpha, "selection", lambda rows, cfg, members: ([], {}, {c: k+1 for k,c in enumerate(members)}))
    study = alpha.research(panel, [dict(at=at.isoformat(), codes=codes)], {})
    rows = [r for r in study["rows"] if r["horizon"] == 5 and r["group"] == 2]
    assert [r["days"] for r in rows] == [12, 12, 12]
    assert rows[0]["gross"] > rows[1]["gross"] > rows[2]["gross"] > 0
    scores = dict(A=1, B=2, C=3, old=0)
    historical = alpha.signals(study, scores, codes, at, "test")
    assert historical["C"]["expectedExcess"] is None and "old" not in historical
    future = alpha.signals(study, scores, codes, alpha.session_at(at, 17), "test")["C"]
    assert future["expectedExcess"] > 0 and future["sampleDays"] == 14
    assert future["expires"] > future["at"]


def test_ties_share_bucket_and_short_samples_do_not_predict():
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    assert alpha.groups(dict(a=1,b=2,c=3)) == dict(a=0,b=1,c=2)
    assert alpha.groups(dict(a=3,b=3))["a"] == alpha.groups(dict(a=3,b=3))["b"]
    study = dict(through="2026-10-30", rows=[dict(clock="10:15", group=2,horizon=3,delay=0,days=2,positiveDays=1)])
    assert alpha.signals(study, dict(a=4), ["a"], at, "trend")["a"]["expectedReturn"] is None


def test_budget_gates_incremental_purchase_and_reprices_covariance():
    from finscope_market_data.paper.classic_recipe import Recipe
    from finscope_market_data.paper.investment_budget import approve, risk_of
    cfg = Recipe(family="AI_TREND", period="1d", riskWindow=5, targetVol=.1)
    prices = [10, 11, 10, 11, 10, 11]
    daily = [dict(close=p, at=f"2026-11-{10+i}T15:00") for i,p in enumerate(prices)]
    market = {"A": [SimpleNamespace(dailyWindow=daily)]}
    book = dict(equity=100000., marks={"A":10.}, positions={})
    proposed = {"A": .9}
    approved, risk, costs = approve(book, proposed, {"A": dict(expectedReturn=.1)}, market, cfg)
    assert 0 < approved["A"] < .9
    assert abs(risk["annualVol"]-.1)<1e-10 and costs["net"]>0
    assert risk_of(approved, market, cfg)[1]["annualVol"] == risk["annualVol"]
    for forecast in (None, 0., -.1):
        weights, risk, costs = approve(book, proposed, {"A": dict(expectedReturn=forecast)}, market, cfg)
        assert weights["A"] == 0 and costs["reason"] and risk["annualVol"] == 0
    assert approve(book, proposed, {"A": dict(expectedReturn=.1)}, {}, cfg)[0]["A"] == 0


def test_drawdown_latch_survives_same_day_selection_and_t1_until_flat():
    from finscope_market_data.paper.classic_recipe import Recipe
    from finscope_market_data.paper.portfolio_risk import protect
    cfg = Recipe(family="AI_TREND", period="1d", drawdownStop=.1)
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    book = dict(equity=8900., pending=[], positions={"A":{}}, riskState={"peak":10000.})
    protect(book, None, {}, at, cfg, False, 10000., persistent=True)
    assert book["riskState"]["halted"]
    book["equity"] = 9001.
    protect(book, None, {}, at.replace(hour=14), cfg, True, 10000., persistent=True)
    next_day = alpha.session_at(at, 1)
    protect(book, None, {}, next_day, cfg, True, 10000., persistent=True)
    assert book["riskState"]["halted"] and book["riskState"]["peak"] == 10000.
    book["positions"] = {}
    protect(book, None, {}, next_day, cfg, True, 10000., persistent=True)
    assert not book["riskState"]["halted"] and book["riskState"]["peak"] == 9001.


def test_journal_tracks_unfilled_opportunity_entry_holding_exit_and_expiry():
    from finscope_market_data.paper.investment_journal import record
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    def point(i, shares, **extra):
        return dict(at=(at+timedelta(minutes=5*i)).isoformat(), holdings=shares, events=[], **extra)
    sig = dict(expires=(at+timedelta(minutes=25)).isoformat(), score=4)
    book = dict(rebalancePlan=dict(status="进行中", legs={"B":dict(remaining=200, reason="等待成交")}))
    first = point(0, {}, selection=dict(signals={"A":sig, "B":sig}, targets={"B":.2}))
    assert [e["stage"] for e in record(book,first)] == ["OBSERVE","READY"]
    fill = dict(code="B", side="BUY", action="成交", quantity=200, price=10., fee=5.,reason="撮合")
    book["rebalancePlan"]["legs"]["B"]["remaining"] = 0
    assert record(book,dict(point(1, {"B":200}),events=[fill]))[0]["stage"] == "ENTER"
    assert record(book,point(2, {"B":200}))[0]["stage"] == "HOLD"
    assert record(book,point(3, {"B":200})) == []
    exited = record(book,dict(point(4, {}),events=[dict(fill,side="SELL")]))
    assert [e["stage"] for e in exited] == ["EXIT","REVIEW"]
    assert [e["stage"] for e in record(book,point(5, {}))] == ["EXPIRED"]
    assert record(book,point(6, {})) == []


def test_mature_untraded_forecasts_share_reference_and_do_not_fill_missing_prices():
    from finscope_market_data.paper.alpha_outcomes import update
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    expiry = alpha.session_at(at, 3)
    codes = "ABCD"
    book = dict(actionWindows={c:{"from":"2026-10-30","through":str(expiry.date()),"exDate":""} for c in codes})
    sig = dict(expectedReturn=.02, expectedExcess=.01, group=2, expires=expiry.isoformat())
    update(book, dict(selection=dict(signals={c:sig for c in codes})), {}, at)
    def bars(t, increment):
        return {c:[SimpleNamespace(observed_at=t, volume=500, open=10+i*increment, high=12,low=9)]
                for i,c in enumerate(codes)}
    entry = at+timedelta(minutes=5)
    update(book, {}, bars(entry,0), entry)
    due = expiry+timedelta(minutes=5)
    data=bars(due,1)
    del data["D"]
    point={}
    update(book, point, data, due)
    rows=point["maturedAlpha"]
    assert len(rows)==4 and not book["alphaForecasts"]
    assert abs(rows[2]["excess"] - .1) < 1e-9 and rows[2]["matched"]==3
    assert rows[3]["gross"] is None and rows[3]["excess"] is None
    again = {}
    update(book, again, data, due)
    assert not again


def test_one_daily_vintage_survives_afternoon_restart_without_extending_forecast():
    import json
    from finscope_market_data.paper.classic_recipe import Recipe
    from finscope_market_data.paper.alpha_outcomes import update
    cfg = Recipe(family="AI_TREND", period="1d", window=3)
    at = datetime(2026, 11, 25, 9, 35, tzinfo=SHANGHAI)
    daily = [dict(close=p, high=p+.1, low=p-.1, at=f"2026-11-{d}T15:00") for d,p in zip([19,20,23,24],[9,11,10,12])]
    bar = SimpleNamespace(observed_at=at, close=12, high=13, low=11, dailyWindow=daily, volume=5000)
    entry = dict(at=at.isoformat(), codes=["A"])
    book = {}
    issued = alpha.issue_daily(book, {"A":[bar]}, entry, cfg, at, lambda: {})
    update(book, dict(dailyAlpha=issued), {}, at)
    book = json.loads(json.dumps(book))
    later = at.replace(hour=14, minute=45)
    assert alpha.issue_daily(book, {"A":[bar]}, entry, cfg, later, lambda: 1/0) is None
    signal = alpha.active_signals(book, later)["A"]
    assert signal == issued["signals"]["A"] and signal["at"] == at.isoformat()
    update(book, dict(selection=dict(signalAt=signal["at"], signals={"A":signal})), {}, later)
    assert list(book["alphaForecasts"]) == [at.isoformat()]
    assert alpha.active_signals(book, datetime.fromisoformat(signal["expires"])) == {}


def test_alternatives_are_sized_from_actual_shares_and_cash_after_t1_and_fees():
    from finscope_market_data.paper import allocation_options
    from finscope_market_data.paper.classic_recipe import Recipe
    at = datetime(2026, 11, 25, 10, 15, tzinfo=SHANGHAI)
    bar = SimpleNamespace(observed_at=at, high=10.1, low=9.9, volume=100000, dailyWindow=[])
    market = {c:[bar] for c in "AB"}
    book = dict(positions={"A":dict(lots=[["2026-11-24",100],["2026-11-25",300]],price=10,cost=4000)},
                marks={"A":10,"B":10},equity=5005,cash=1005)
    sig = dict(at=at.isoformat(),expires=alpha.session_at(at,3).isoformat(),expectedReturn=.05,
               formationPrice=10,score=1,id="B")
    cfg = Recipe(family="AI_TREND",period="1d",exposure=1,maxWeight=1,holdings=2)
    opts = allocation_options.build(book, {"B":1.}, {"A":dict(sig,expectedReturn=0,id="A"),"B":sig}, market,cfg,at,{})
    hold, partial, full = opts
    assert hold["shares"] == {"A":400} and hold["net"] == 0
    assert full["shares"] == {"A":300,"B":100} and full["cash"] >= 0
    assert full["commission"] == 10 and full["stampTax"] == .5 and full["slippage"] == 1
    assert full["gross"] == 50 and full["net"] == 38.5 and "T+1" in full["limits"]["A"]
    assert partial["shares"] == full["shares"] and full["blocked"]
    assert hold["riskPenalty"] == hold["utility"] == 0
    assert partial["utility"] is None and partial["blocked"]
    assert allocation_options.rule_choice(opts)["key"] == "HOLD"
    # In the afternoon the original reference price, rather than another three-day forecast, determines remaining upside.
    later = at.replace(hour=14, minute=45)
    assert allocation_options.remaining_return(sig, 10.5, {"B":10.}, later) == 0
    assert allocation_options.remaining_return(sig, 10.5, {}, later) is None


def test_replay_links_following_session_and_excludes_other_plans():
    import json
    import sqlite3
    from finscope_market_data.paper import allocation_replay
    from finscope_market_data.paper.classic_recipe import Recipe
    stamp = "2026-11-25T14:45:00+08:00"
    later = "2026-11-26T09:35:00+08:00"
    point = dict(at=stamp, selection=dict(ai=dict(evidence=dict(alternatives=[{"key":"HOLD"}]))))
    fill = dict(action="成交", code="A", side="BUY", quantity=100, fee=5, reason="模拟成交", planAt=stamp)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE paper_point(id,at,point)")
        db.execute("INSERT INTO paper_point VALUES (17,?,?)",
                   (later,json.dumps(dict(events=[fill,dict(fill,planAt=later)],ruleEvents=[dict(fill,quantity=200)]))))
        allocation_replay.attach(db,17,[point],Recipe(family="AI_TREND",period="1d"))
    replay = point["allocationReplay"]
    assert replay["through"] == later and replay["ai"]["A"]["fee"] == 5
    assert replay["ai"]["A"]["filled"] == 100 and replay["rule"]["A"]["filled"] == 200
