from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from finscope_market_data.paper import classic_components as components
from finscope_market_data.paper.classic_recipe import Recipe, program
from finscope_market_data.paper.classic_universe import as_of, schedule, active_codes, polling_codes
from finscope_market_data.paper.engine import SHANGHAI, new_book


def sample_rows(up=True):
    prices = [10, 10.2, 10.5, 10.4, 10.6, 10.7, 11.] if up else [11, 10.9, 11., 10.8, 10.6, 10.5, 10.]
    rows = []
    for i, price in enumerate(prices):
        at = (datetime(2026, 11, 26, 14, 15, tzinfo=SHANGHAI) + timedelta(minutes=i*5)).isoformat()
        candle = dict(at=at, close=price, volume=10000, high=price+.1, low=price-.1)
        rows.append(dict(**candle, completedBars={"5m": candle}))
    return rows


@pytest.mark.parametrize("family,preferred", [("TREND","600000"),("MOMENTUM","600000"),
                                             ("REVERSION","600001"),("MULTI","600000")])
def test_compiled_strategies_choose_from_dated_pool(family, preferred):
    cfg = Recipe(family=family, period="5m", holdings=1)
    env = {}
    exec(program(cfg).code, env)
    rows = {"600000": sample_rows(), "600001": sample_rows(False), "600002": sample_rows()}
    ctx = dict(bars=rows, selectionBase=["600000","600001"], at=rows["600000"][-1]["at"],
               positions={}, positionDetails={}, state={})
    decision = env["decide"](ctx)
    assert decision["weights"] == {preferred: .4}
    assert set(decision["state"]["selection"]["candidates"]) == {"600000", "600001"}
    assert env["decide"]({**ctx, "state": decision["state"]})["weights"] == {}
    assert components.indicators(rows["600000"][:-1],cfg.model_dump()) is None


def test_allocation_caps_and_weekly_rebalance():
    cfg = Recipe(family="MOMENTUM", allocation="INVERSE_VOL", maxWeight=.5, exposure=.9)
    data = {"a":{"volatility":.1},"b":{"volatility":.2}}
    assert components.portfolio(["a","b"],data,{},cfg.model_dump()) == pytest.approx({"a":.5,"b":.3})
    assert components.percentiles({"a":1,"b":1,"c":3}) == {"a":.5,"b":.5,"c":1.}
    with pytest.raises(ValidationError):
        Recipe(family="TREND", holdings=5, poolSize=4)
    cfg = Recipe(family="TREND", period="5m", rebalance="WEEKLY")
    env = {}
    exec(program(cfg).code, env)
    ctx = dict(bars={"a":sample_rows()}, selectionBase=["a"], at="2026-11-26T14:45:00+08:00",
               positions={},positionDetails={},state={})
    decision = env["decide"](ctx)
    assert decision["weights"]
    assert not env["decide"]({**ctx,"at":"2026-11-27T14:45:00+08:00","state":decision["state"]})["weights"]


def test_late_discovery_report_and_departed_position(tmp_path):
    directory = tmp_path / "discovery-research"
    directory.mkdir()
    for day, published, code in [("23","23T16:00","600001"),("24","26T16:00","600002"),("25","25T16:00","600003")]:
        (directory / f"2026-11-{day}.json").write_text(json.dumps(dict(as_of_date="2026-11-"+day,
            retrieved_at="2026-11-"+published, candidates=[dict(code=code,name="示例")])))
    at = datetime(2026, 11, 26, 14, 45, tzinfo=SHANGHAI)
    timeline = schedule(SimpleNamespace(path=tmp_path/"paper.db"), "DISCOVERY", at+timedelta(days=1), at-timedelta(days=4))
    assert as_of(timeline,at-timedelta(days=1))["codes"] == ["600001"]
    assert as_of(timeline,at+timedelta(days=1))["codes"] == ["600003"]
    assert as_of(timeline,at-timedelta(days=4)) is None
    book = new_book(10000)
    book["positions"]["600001"] = {}
    assert active_codes(as_of(timeline,at),book) == ["600003","600001"]


def test_poll_after_a_new_publication_can_still_process_the_preceding_bar():
    end = datetime(2026, 11, 26, 14, 45, tzinfo=SHANGHAI)
    now = end + timedelta(seconds=12)
    first = dict(at=(end-timedelta(days=1)).isoformat(), codes=["600001"])
    second = dict(at=(end+timedelta(seconds=4)).isoformat(), codes=["600002"])
    timeline = [first, second]
    book = new_book(10000)
    assert polling_codes(timeline, book, now-timedelta(minutes=5), now) == ["600001", "600002"]
    assert active_codes(as_of(timeline, end), book) == ["600001"]


@pytest.mark.asyncio
@pytest.mark.parametrize("execution_version", [1, 2])
async def test_forward_executes_frozen_classic_program_and_replaces_members(tmp_path, monkeypatch, execution_version):
    from finscope_market_data.models import MinutePriceBar, StockSymbol
    from finscope_market_data.paper.lab import PaperLab
    from finscope_market_data.paper.python_runtime import image_id
    from finscope_market_data.overnight.engine import expected_times

    try:
        image = image_id()
    except (OSError, ValueError):
        pytest.skip("需要本地策略运行镜像")
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    async def no_actions(*args):
        return []
    monkeypatch.setattr(lab, "action_events", no_actions)
    clock = datetime(2026, 11, 25, 14, 40, tzinfo=SHANGHAI)
    monkeypatch.setattr("finscope_market_data.paper.lab.stamp", lambda: clock)
    recipe = Recipe(family="MOMENTUM", period="5m", base="DISCOVERY", holdings=1)
    frozen = program(recipe)
    request = dict(pool="COHORT", source="test", capital=10000, codes=["600001"], origin="test",
                   autoStart=True, recipe=recipe.model_dump(), executionVersion=execution_version)
    job = lab.jobs.submit(request)["jobId"]
    lab.jobs.save_version(job, request, frozen, image, "a"*64, {})
    timelines = {"DISCOVERY":[dict(at="2026-11-24T16:00:00+08:00",codes=["600001"]),
                              dict(at="2026-11-25T16:00:00+08:00",codes=["600002"])]}
    data = {}
    for code in ("600001", "600002"):
        rows = []
        for day in ("2026-11-25", "2026-11-26"):
            for i, minute in enumerate(expected_times("15:00")):
                price = 10+i*.01
                rows.append(MinutePriceBar(symbol=StockSymbol(code=code,market="SH"),frequency_minutes=5,
                            observed_at=datetime.fromisoformat(day+"T"+minute).replace(tzinfo=SHANGHAI),
                            open=price,close=price+.01,low=price-.01,high=price+.02,volume=50000))
        data[code]=rows
    for day in (25,26):
        for minute in (45,50,55):
            clock = datetime(2026,11,day,14,minute,5,tzinfo=SHANGHAI)
            with lab.db() as db:
                row = db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id)").fetchone()
            await lab.update_account(row,data,clock,timelines=timelines)
    detail = lab.detail(1,"2026-11-26")
    book = detail["book"]
    assert book["fills"] == 3 and list(book["positions"]) == ["600002"]
    assert detail["points"][0]["selection"]["base"] == ["600002"]
    assert {e["side"] for e in detail["points"][-1]["events"] if e["action"] == "成交"} == {"SELL","BUY"}


@pytest.mark.asyncio
async def test_alpha_forward_commits_both_books_and_stock_journal_once(tmp_path, monkeypatch):
    from functools import partial
    from finscope_market_data.models import MinutePriceBar, StockSymbol
    from finscope_market_data.paper import lab as paper
    from finscope_market_data.paper.live_allocation import OptionDecision, LiveAllocation
    from finscope_market_data.paper.python_runtime import image_id

    try:
        image = image_id()
    except (OSError, ValueError):
        pytest.skip("需要本地策略运行镜像")
    lab = paper.PaperLab(tmp_path/"paper.db", lambda: None)
    times = ["09:35", "09:40", "10:15", "10:20", "10:25", "14:45"]
    clock = datetime(2026, 11, 25, 9, 30, tzinfo=SHANGHAI)
    monkeypatch.setattr(paper, "stamp", lambda: clock)
    codes = ["600001","600002","600003"]
    daily = [dict(at=f"2026-11-{d}T15:00:00+08:00",open=p,high=p+.1,low=p-.1,close=p,volume=50000)
             for d,p in zip([16,17,18,19,20,23,24],[9,9.4,9.2,9.8,9.5,10.1,10.3])]
    async def features(code, bars, end, **kwargs):
        return [b.model_copy(update={"dailyWindow": daily}) for b in bars]
    async def actions(*args):
        return []
    monkeypatch.setattr(lab.features, "attach", features)
    monkeypatch.setattr(lab, "action_events", actions)
    study = dict(through="2026-11-20",rows=[dict(group=i,clock="09:35",days=25,positiveDays=18,
                  gross=.1,excess=.03,horizon=3,delay=0) for i in range(3)])
    monkeypatch.setattr(lab.alpha, "for_version", lambda version: study)
    calls = []
    def ask(url,evidence):
        calls.append(evidence)
        return OptionDecision(model="test",option="PARTIAL",reason="使用一半仓位")
    monkeypatch.setattr(paper,"LiveAllocation",partial(LiveAllocation,ask=ask))
    recipe = Recipe(family="AI_TREND",period="1d",window=3,holdings=1,riskWindow=5)
    frozen = program(recipe)
    request = dict(pool="COHORT",source="test",capital=10000,codes=codes,origin="test",
                   autoStart=True,recipe=recipe.model_dump(),executionVersion=2)
    job = lab.jobs.submit(request)["jobId"]
    lab.jobs.save_version(job,request,frozen,image,"a"*64,{})
    timeline = {"COHORT":[dict(at=clock.isoformat(),codes=codes)]}
    data = {c:[] for c in codes}
    for minute in times:
        end=datetime.fromisoformat("2026-11-25T"+minute).replace(tzinfo=SHANGHAI)
        clock=end+timedelta(seconds=5)
        for c in codes:
            data[c].append(MinutePriceBar(symbol=StockSymbol(code=c,market="SH"),frequency_minutes=5,
                           observed_at=end,open=10,close=10,high=10.1,low=9.9,volume=50000))
        with lab.db() as db:
            row=db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id)").fetchone()
        await lab.update_account(row,data,clock,timelines=timeline)
    detail=lab.detail(1,"2026-11-25")
    assert len(calls)==2 and calls[0]["candidates"][codes[0]]["signal"]["expectedReturn"] == .1
    assert len(detail["points"]) == len(times)
    assert calls[0]["signalAt"] == calls[1]["signalAt"] == detail["points"][0]["at"]
    assert len(detail["book"]["alphaForecasts"]) == 1
    morning, afternoon = [p for p in detail["points"] if p.get("allocationReplay")]
    assert morning["allocationReplay"]["ai"][codes[0]]["filled"] == 200
    assert morning["allocationReplay"]["rule"][codes[0]]["filled"] == 400
    paired = next(r for r in detail["executionQuality"]["cases"] if r["start"] == morning["at"])
    assert paired["ai"]["filled"] == 200 and paired["rule"]["filled"] == 400
    assert paired["ai"]["opening"]["approvedAt"] == paired["rule"]["opening"]["approvedAt"]
    assert paired["ai"]["opening"]["approvedAt"] == paired["ai"]["fills"][0]["available"]
    assert len(paired["ai"]["fills"]) == 1 and paired["ai"]["remaining"] == 0
    assert paired["ai"]["total"] == paired["ai"]["friction"] == 6
    lesson = detail["executionQuality"]["lesson"]
    assert lesson["asOf"] == detail["points"][-1]["at"]
    report = paper.Review(at=lesson["asOf"],model="test",text="收盘记录",
                          executionLesson=dict(caseId=lesson["caseId"],source=lesson["source"],asOf=lesson["asOf"],text="模拟滑点影响成交。"))
    assert lab.save_review(1,report)["executionLesson"]["evidence"] == lesson
    assert lab.save_review(1,report) == lab.detail(1,"2026-11-25")["review"]
    assert afternoon["selection"]["ai"]["evidence"]["previous"]["option"] == "PARTIAL"
    assert afternoon["selection"]["ai"]["evidence"]["positions"][codes[0]]["frozen"] == 200
    assert detail["points"][-1]["holdings"][codes[0]]==200
    assert detail["book"]["ruleShadow"]["positions"][codes[0]]["lots"][0][1]==400
    assert detail["points"][-1]["ruleComparison"]["fills"]==1
    assert {"OBSERVE","READY","ENTER"} <= {r["stage"] for r in detail["investmentJournal"]}
    assert lab.detail(1,"2026-11-24")["investmentJournal"]==[]
    # A restarted poll sees the same bar and never duplicates a committed transition.
    with lab.db() as db:
        latest=db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id)").fetchone()
    await lab.update_account(latest,data,clock,timelines=timeline)
    assert lab.detail(1,"2026-11-25")["investmentJournal"] == detail["investmentJournal"]
