from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import decision_inputs, quote_sensitivity, signal_horizons, signal_studies
from finscope_market_data.paper.engine import Rule, SHANGHAI
from finscope_market_data.paper.lab import PaperLab


def bar(day, clock, price, volume=50000):
    at = datetime.fromisoformat(f"2026-12-{day}T{clock}").replace(tzinfo=SHANGHAI)
    return SimpleNamespace(observed_at=at, open=price, close=price, high=price+.1, low=price-.1,
                           volume=volume, actionsVerified=True, actions=[])


def test_common_horizon_sample_keeps_original_top_picks_and_excludes_missing_intermediate_sessions():
    top, peer = "600001", "600002"
    data = {top: [bar("04", "14:55", 10), bar("07", "09:35", 12, 100), bar("08", "15:00", 13)],
            peer: [bar("04", "14:55", 10), bar("07", "09:35", 8), bar("08", "15:00", 8)]}
    windows = (signal_horizons.TAIL_WINDOWS[0], signal_horizons.TAIL_WINDOWS[-2])
    day = data[top][0].observed_at.date()

    def compare():
        return signal_horizons.compare(data, {day: {top: 2, peer: 1}}, 3200, slots=1, windows=windows,
                                       entry_clock="14:55")["rows"]

    opening, second = compare()
    assert opening["common"]["withUnsold"] == 1
    assert opening["common"]["gross"] == pytest.approx(.2)
    assert opening["common"]["poolExcess"] > 0
    assert second["common"]["measured"] == 1
    data[top].pop(1)
    opening, second = compare()
    assert second["available"]["measured"] == 0 and opening["common"]["net"] is None
    data[top].insert(1, bar("07", "09:35", 12))
    data[top][1].actions = [{"termsKnown": False}]
    assert compare()[1]["available"]["measured"] == 0


def test_quote_revisions_can_change_buys_but_never_reprice_the_execution(tmp_path):
    lab = PaperLab(tmp_path/"paper.db", lambda: None)
    rule = Rule(name="动量", hypothesis="比较", terms=[dict(feature="momentum", window=2, weight=1)],
                slots=1, entry=.02, exit=-.02)
    code = "600001"
    bars = [bar("07", t, x) for t, x in (("09:35", 10), ("09:40", 10), ("09:45", 10.5),
                                          ("09:50", 10), ("09:55", 11))]
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'test',?,'{}','2026-12-01')",
                   (json.dumps(dict(rule=rule.model_dump(), capital=3200)),))
        for n in (3, 4, 5):
            window = bars[:n]
            if n > 3:
                window = [bar("07", "09:35", 10.5), *window[1:]]
            end = window[-1].observed_at
            ready = end + timedelta(seconds=2)
            stamp = end.isoformat()
            db.execute("INSERT INTO paper_point VALUES(1,?,?)", (stamp, json.dumps(dict(scores={code: 0}))))
            db.execute("INSERT INTO paper_decision_input VALUES(1,?,?)",
                       (stamp, decision_inputs.encode({code: window}, [code], end, ready)))
        early = signal_studies.collect(lab.jobs, db, bars[3].observed_at)["records"][0]["result"]
        late = signal_studies.collect(lab.jobs, db, ready)["records"][0]["result"]
        assert quote_sensitivity.latest_inputs(db, 1, bars[0].observed_at) == []
    assert early["points"] == 1 and early["changedScores"] == 0
    assert late["points"] == 3 and late["changedBuys"] > 0 and late["changedFills"] > 0
    assert late["arms"]["当时行情"]["fills"] == 1
    assert late["arms"]["后续修订"]["fills"] == 0


def test_dated_publication_does_not_replace_later_results(tmp_path):
    def study(day):
        return dict(asOf=f"2026-12-{day}T15:00:00+08:00", revisions={"day": day})
    signal_studies.publish(tmp_path, study("08"))
    signal_studies.publish(tmp_path, study("07"))
    assert signal_studies.latest(tmp_path) == study("08")
    assert signal_studies.latest(tmp_path, "2026-12-07") == study("07")
    assert signal_studies.latest(tmp_path, "2026-12-06") == {}


def test_account_replay_requires_original_fills_positions_and_each_decision_to_reconcile(tmp_path):
    from finscope_market_data.paper.engine import advance, new_book, settle_fill

    lab = PaperLab(tmp_path/"paper.db", lambda: None)
    rule = Rule(name="动量", hypothesis="比较", terms=[dict(feature="momentum", window=2, weight=1)],
                slots=1, entry=.02, exit=-.02)
    code = "600001"
    previous = "2026-12-04T15:00:00+08:00"
    quote = [bar("07", t, x) for t, x in (("09:35", 10), ("09:40", 9.9), ("09:45", 9.5))]
    at = quote[-1].observed_at
    ready = at + timedelta(seconds=3)
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES (1,'test',?,'{}','2026-12-01')",
                   (json.dumps(dict(rule=rule.model_dump(), capital=3200)),))
        trade = dict(code=code, side="BUY", action="成交", quantity=100, price=10, fee=5)
        previous_point = dict(at=previous, events=[trade], equity=3195, cash=2195, holdings={code: 100}, positionValues={code: 1000})
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (previous, json.dumps(previous_point)))
        original = new_book(3200)
        settle_fill(original, code, "BUY", previous[:10], 100, 1000, 5)
        point = advance(original, rule, {code: quote}, at, ready, 3200)
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (at.isoformat(), json.dumps(point)))
        db.execute("INSERT INTO paper_decision_input VALUES(1,?,?)",
                   (at.isoformat(), decision_inputs.encode({code: quote}, [code], at, ready)))
        matched = quote_sensitivity.study(db, 1, rule, 3200, ready)["accountReplay"]
        assert matched["matched"] == matched["points"] == 1
        assert matched["initialHoldings"] == 1 and matched["initialCash"] == 2195
        assert matched["arms"]["当时行情"]["net"] == pytest.approx(3145/3195-1)
        db.execute("UPDATE paper_point SET point=json_set(point,'$.cash',1000) WHERE at=?", (at.isoformat(),))
        rejected = quote_sensitivity.study(db, 1, rule, 3200, ready)["accountReplay"]
        assert rejected["matched"] == 0 and "arms" not in rejected


def test_development_factor_tool_uses_requested_clock_budget_and_exit_horizon():
    code = "600001"
    data = {code: [bar("04", "10:20", 10), bar("04", "10:30", 10),
                   bar("07", "09:35", 12), bar("07", "15:00", 11)]}
    config = signal_horizons.FactorWindowStudy(factor="压力反转", signal_clock="10:20", top=1, exit_days=[1])
    at = data[code][0].observed_at
    result = config.evaluate(data, [(at, {"压力反转": {code: 1.0}})], 3200)
    assert result["budget"] == 3200 and result["selected"] == 1
    assert result["rows"][0]["available"]["gross"] == pytest.approx(.2)
    assert result["rows"][-1]["available"]["net"] < .1
    assert result["rows"][-1]["common"]["measured"] == 0
    with pytest.raises(ValueError, match="同一交易时段"):
        signal_horizons.FactorWindowStudy(factor="压力反转", signal_clock="11:30")


def test_continuous_accounts_keep_frozen_ranking_cash_and_maturing_lots():
    from finscope_market_data.paper.signal_portfolios import PortfolioStudy, compare

    expensive, cheap = "600001", "600002"
    panel = {}
    for code, price in ((expensive, 24), (cheap, 10)):
        panel[code] = [bar(d, t, price) for d in ("04", "07", "08", "09")
                       for t in ("09:35", "14:45", "14:55", "15:00")]
    dates = [panel[cheap][i].observed_at.date() for i in (0, 4, 8)]
    scores = {day: {expensive: 2, cheap: 1} for day in dates}
    # Dec 8 open must leave Friday's mature lot in the book and retry on Dec 9.
    panel[expensive][8].estimated_volume = True
    terms = PortfolioStudy(factor="test", counts=[1], capitals=[2000, 11000], hold_days=[2])
    report = compare(panel, scores, terms)
    assert all(r == [(expensive, 2)] for r in report["rankings"].values())
    assert len(report["pairs"]) == 4
    assert all(p["net"] == p["feeSaving"] == p["gross"] == 0 and not p["stocks"] for p in report["pairs"])
    paired = compare(panel, scores, terms.model_copy(update=dict(counts=[2], methods=["SCORE", "EQUAL"])))
    assert any(p["stocks"] for p in paired["pairs"])
    for pair in paired["pairs"]:
        assert sum(v for _, v in pair["stocks"]) + pair["rounding"] == pytest.approx(pair["gross"])
        assert pair["gross"] + pair["feeSaving"] == pytest.approx(pair["netYuan"])
    small, large = [r for r in report["arms"] if r["method"] == "EQUAL" and not r["pooled"]]
    assert small["fills"] == 0 and small["blocked"]["可分配预算不足一手"] == 3
    assert large["blocked"]["缺少可核验的五分钟行情"] == 1
    assert large["curve"][1]["cash"] < large["curve"][0]["cash"]
    assert large["curve"][2]["cash"] == large["curve"][1]["cash"]
    assert large["positions"] == 0 and large["cash"] == large["equity"]
    assert large["equity"] - large["capital"] == pytest.approx(large["realized"] + large["unrealized"])


def test_mechanism_studies_find_nonstandard_id_and_respect_publication_time(tmp_path):
    from finscope_market_data.paper.alpha_daily import save

    lab = PaperLab(tmp_path/"paper.db", lambda: None)
    rule = Rule(name="动量资产", hypothesis="验证", terms=[dict(feature="momentum", window=2, weight=1)],
                slots=1, entry=.02, exit=-.02)
    b = bar("07", "09:35", 10)
    at = b.observed_at
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(52,'test',?,'{}','2026-12-01')",
                   (json.dumps(dict(rule=rule.model_dump(), capital=2000)),))
        db.execute("INSERT INTO paper_point VALUES(52,?,?)", (at.isoformat(), json.dumps(dict(scores={}))))
        db.execute("INSERT INTO paper_decision_input VALUES(52,?,?)",
                   (at.isoformat(), decision_inputs.encode({"600001": [b]}, ["600001"], at, at)))
        study = signal_studies.collect(lab.jobs, db, at)
    assert [r["version"] for r in study["records"]] == [52]
    save(tmp_path/"existing-strategy-A06-study.json", dict(start="2026-11-01", end="2026-12-01", net=.02,
                                                           knownAt=(at+timedelta(seconds=1)).isoformat()))
    assert len(signal_studies.research_notes(tmp_path, study)) == 1
    study["asOf"] = (at+timedelta(seconds=2)).isoformat()
    assert signal_studies.research_notes(tmp_path, study)[1]["metrics"]["net"] == .02


@pytest.mark.asyncio
async def test_factor_gateway_reuses_job_scores_and_labels_but_charges_new_source(tmp_path, monkeypatch):
    import gzip
    from finscope_market_data.paper import analysis, gateway

    code = "600001"
    rows = [bar(d, t, 10) for d in ("04", "07") for t in ("09:35", "14:45", "14:55", "15:00")]
    panel = {code: [{**{k: v for k, v in vars(b).items() if k != "observed_at"},
                     "at": b.observed_at.isoformat(), "estimated_volume": False} for b in rows]}
    data = tmp_path/"dev.gz"
    with gzip.open(data, "wt") as stream:
        json.dump(panel, stream)
    config = tmp_path/"research.json"
    config.write_text(json.dumps(dict(developmentFile=str(data), memory=[], image="fixture", capital=10000)))
    calls, labels = [], []
    original = analysis.trading_targets

    def counted(*args):
        labels.append(1)
        return original(*args)

    def replay(dataset, source, *args, **kwargs):
        calls.append(source)
        return {}, [(b.observed_at, {"x": {code: 1}}) for b in dataset[code]]

    monkeypatch.setattr(analysis, "trading_targets", counted)
    monkeypatch.setattr(gateway, "development_replay", replay)
    api = gateway.development_tools(config)
    arguments = dict(code="def factors(bars): return {}", targets=["tail_next_open"])
    await api.call_tool("evaluate_factor", arguments)
    options = dict(factor="x", counts=[1], hold_days=[1], capitals=[10000])
    reply = await api.call_tool("evaluate_factor", dict(**arguments, portfolio_study=options))
    assert "portfolios" in str(reply) and "EQUAL" in str(reply)
    await api.call_tool("evaluate_factor", dict(code=arguments["code"], targets=["tail_next_close"]))
    await api.call_tool("evaluate_factor", dict(code=arguments["code"]+"\n# v2", targets=["tail_next_open"]))
    assert len(calls) == 2 and len(labels) == 1
    other_job = gateway.development_tools(config)
    await other_job.call_tool("evaluate_factor", arguments)
    assert len(calls) == 3 and len(labels) == 2


def test_covariance_allocations_use_only_synchronized_returns_and_reserve_missing_weights():
    from finscope_market_data.paper.signal_portfolios import funding_weights
    ranked = {"A": 2., "B": 1., "C": 0.}
    a = {t: (t % 5 - 2)*.001 for t in range(12)}
    b = {t: (t % 3 - 1)*.02 for t in range(12)}
    for method in ("RISK_BUDGET", "MIN_VARIANCE"):
        weights, skipped = funding_weights(ranked, {"A": a, "B": b}, method)
        assert sum(weights.values()) == pytest.approx(2/3)
        assert weights["A"] > weights.get("B", 0)
        assert "C" not in weights and sum(skipped.values()) == 1
        mismatch, reasons = funding_weights(ranked, {"A": a, "B": {k+1: v for k, v in b.items()}}, method)
        assert not mismatch and reasons["缺少同步风险样本"] == 2


def test_partial_final_session_cannot_change_daily_account_result():
    from finscope_market_data.paper.signal_portfolios import PortfolioStudy, compare
    code = "600001"
    rows = [bar("04", clock, 10) for clock in ("14:45", "14:55", "15:00")]
    scores = {rows[0].observed_at.date(): {code: 1}}
    terms = PortfolioStudy(factor="x", capitals=[10000], counts=[1], hold_days=[1], methods=["EQUAL"])
    original = compare({code: rows}, scores, terms)
    rows.append(bar("07", "09:35", 15))
    assert original == compare({code: rows}, scores, terms)
