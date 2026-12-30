from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from finscope_market_data.paper.engine import SHANGHAI, Rule, advance, new_book
from finscope_market_data.paper.lab import PaperLab, Research


RULE = Rule(name="动量", hypothesis="短窗上涨延续", terms=[dict(feature="momentum",window=2,weight=1)],
            entry=0.01, exit=-0.01, slots=1)
START = datetime(2026, 11, 23, 10, 0, tzinfo=SHANGHAI)


def bars(prices):
    return {"600000":[SimpleNamespace(close=p, open=p, high=p+.1, low=p-.1, volume=100000)
                      for p in prices]}


def test_signal_waits_for_observable_fill_and_sell_obeys_t_plus_one():
    book = new_book(10000)
    first = advance(book,RULE,bars([9,9.5,10]),START,START+timedelta(seconds=5),10000)
    assert first["events"][0]["side"] == "BUY" and book["fills"] == 0
    for minutes in [5,10]:
        end = START + timedelta(minutes=minutes)
        advance(book,RULE,bars([9.9,10,10]),end,end,10000)
    assert book["fills"] == 1 and book["cash"] >= 0 and book["fees"] == 5
    for minutes in [15,20]:
        end = START + timedelta(minutes=minutes)
        point = advance(book,RULE,bars([10,9.9,9.7]),end,end,10000)
    assert point["events"] == [] and book["pending"] == [] and book["fills"] == 1
    end = START + timedelta(days=1)
    advance(book,RULE,bars([10,9.9,9.7]),end,end,10000)
    advance(book,RULE,bars([10,9.9,9.7]),end+timedelta(minutes=5),end+timedelta(minutes=5),10000)
    assert book["fills"] == 2 and not book["positions"]
    assert book["cash"] == round(10000 + book["realized"],2)


def test_native_entry_allocation_independently_changes_rank_holdings_and_budget():
    from finscope_market_data.paper.engine import EntryAllocation

    history = {code: bars([9, 9.5, 10])["600000"] for code in ("600001", "600002", "600003")}
    ranking = {"600001": .1, "600002": .09, "600003": .08}
    order = {"600001": "b", "600002": "a"}
    point = advance(new_book(10000), RULE, history, START, START, 10000,
                    decide=lambda *_: (None, ranking),
                    entry_allocation=EntryAllocation(1, 2, .22, lambda _, code: order[code]))
    [event] = point["events"]
    assert (event["code"], event["rank"], event["budget"]) == ("600002", 2, 2200.)


def test_deployment_is_idempotent_and_starts_in_cash(tmp_path):
    lab = PaperLab(tmp_path/"lab.db", lambda:None)
    spec = Research(rule=RULE,pool="WATCHLIST",source="snapshot",capital=10000,codes=["600000"],origin="test")
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'x',?,'{}','now')",(spec.model_dump_json(),))
    lab.deploy(1)
    started = lab.catalog()[0]["started"]
    lab.deploy(1)
    assert lab.catalog()[0]["started"] == started
    assert lab.catalog()[0]["book"]["cash"] == 10000
    assert lab.detail(1,"")["points"] == []


def test_backtest_removal_is_reversible_and_preserves_version_and_account(tmp_path):
    lab = PaperLab(tmp_path / "lab.db", None)
    spec = Research(rule=RULE, pool="WATCHLIST", source="snapshot", capital=10000, codes=["600000"], origin="test")
    history = '{"curve":[{"equity":10000},{"equity":9000}]}'
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'original',?,?,'now')", (spec.model_dump_json(), history))
    lab.deploy(1)
    before = lab.catalog()[0]
    assert before["hasBacktest"] and before["backtestRemovedAt"] is None
    with lab.db() as db:
        db.execute("INSERT INTO paper_backtest_removal VALUES(1,'other',?)", (START.isoformat(),))
    assert lab.catalog()[0] == before
    with lab.db() as db:
        db.execute("UPDATE paper_backtest_removal SET fingerprint='original' WHERE version=1")
    assert lab.catalog()[0] == dict(before, backtestRemovedAt=START.isoformat())
    with lab.db() as db:
        assert db.execute("SELECT history FROM paper_version WHERE id=1").fetchone()[0] == history
        db.execute("DELETE FROM paper_backtest_removal WHERE version=1")
    assert lab.catalog()[0] == before


def test_account_resolves_pending_target_names_before_any_trade(tmp_path):
    lab = PaperLab(tmp_path/"lab.db", lambda: None, name_lookup=lambda codes: {c: "目标股" for c in codes})
    spec = Research(rule=RULE, pool="COHORT", source="snapshot", capital=10000, codes=["600000"], origin="test")
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'x',?,'{}','now')", (spec.model_dump_json(),))
    lab.deploy(1)
    with lab.db() as db:
        db.execute("""UPDATE paper_account SET book=json_set(book,'$.crossTargets',json_object('600001',0.3))
                      WHERE id=1""")
    detail = lab.detail(1, "")
    assert detail["stockNames"]["600001"] == "目标股"
    assert detail["book"]["positions"] == {} and not detail["points"]


def test_invalid_thresholds():
    with pytest.raises(ValueError):
        Rule.model_validate({**RULE.model_dump(),"exit":2})


@pytest.mark.asyncio
async def test_quote_batch_timeout_preserves_available_results_and_cancels_pending():
    import asyncio
    from finscope_market_data.paper.minute_poll import quote_batch

    cancelled = asyncio.Event()

    async def fetch(code):
        if code == "fast":
            return [1]
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    result, pending = await quote_batch(["fast", "slow"], fetch, timeout=.05)
    assert result == {"fast": [1]}
    assert pending == {"slow"} and cancelled.is_set()


def test_poll_audit_distinguishes_timeout_error_and_late_bar(tmp_path):
    from finscope_market_data.paper.minute_poll import quote_gaps

    lab = PaperLab(tmp_path / "lab.db", lambda: None)
    with lab.db() as db:
        quote_gaps(db, START+timedelta(seconds=3), {"A", "B", "C", "D"},
                   {"A": START, "B": START-timedelta(minutes=5)}, {"C"}, {"D"})
        outcomes = dict(db.execute("SELECT code,outcome FROM paper_minute_poll_gap"))
    assert outcomes == {"B": "LATE_BAR", "C": "TIMEOUT", "D": "FETCH_ERROR"}


def test_quote_budget_ends_at_next_close_without_using_the_publication_delay():
    from finscope_market_data.paper.minute_poll import quote_budget

    assert quote_budget(START, START + timedelta(seconds=1)) == 0
    assert quote_budget(START + timedelta(seconds=3), START + timedelta(seconds=4)) == 275
    assert quote_budget(START + timedelta(minutes=4), START + timedelta(minutes=4, seconds=55)) == 5
    assert quote_budget(START, START + timedelta(seconds=5)) == 0


@pytest.mark.asyncio
async def test_slow_quotes_and_python_do_not_block_ready_accounts_or_repeat_an_update(tmp_path, monkeypatch):
    import asyncio
    import json
    from collections import Counter
    from finscope_market_data.paper import lab as module, minute_poll

    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    now = START + timedelta(seconds=5)
    monkeypatch.setattr(module, "stamp", lambda: now)
    with lab.db() as db:
        for version, kind, codes in [(1, "python", ["A"]), (2, "python", ["A"]),
                                     (3, "native", ["A"]), (4, "native", ["B", "A"]), (5, "python", ["A"])]:
            spec = json.dumps(dict(rule=dict(kind=kind), codes=codes))
            db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}','now')", (version, str(version), spec))
            db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,'now','{}','RUNNING')", (version,))

    slow_quote = asyncio.Event()
    slow_python = asyncio.Event()
    active = {i: asyncio.Event() for i in range(1, 6)}
    calls, requests = Counter(), Counter()

    async def fetch(code, *, expected):
        assert expected == START
        requests[code] += 1
        if code == "B":
            await slow_quote.wait()
        return [SimpleNamespace(observed_at=START)]

    async def evaluate(row, data, at, **_):
        version = row["id"]
        assert set(data) == set(json.loads(row["spec"])["codes"])
        calls[version] += 1
        active[version].set()
        if version in (1, 2, 5):
            await slow_python.wait()
        return minute_poll.AccountOutcome.COMMITTED, START

    monkeypatch.setattr(lab, "bars", fetch)
    monkeypatch.setattr(lab, "update_account", evaluate)
    async with asyncio.TaskGroup() as workers:
        poll = workers.create_task(lab._minute_poll(workers))
        try:
            for i in (1, 2, 3, 5):
                await asyncio.wait_for(active[i].wait(), 2)
            assert not poll.done() and not active[4].is_set()
            assert requests == {"A": 1, "B": 1}
            slow_quote.set()
            await asyncio.wait_for(poll, 2)
            await asyncio.wait_for(active[4].wait(), 2)
            now += timedelta(seconds=25)
            await asyncio.wait_for(lab._minute_poll(workers), 2)
        finally:
            slow_python.set()
            slow_quote.set()
    assert calls == {1: 1, 2: 1, 3: 2, 4: 2, 5: 1}
    with lab.db() as db:
        first, retry = minute_poll.by_slot(db, START.date().isoformat(), 1)["10:00"]
    assert first["account"]["outcome"] == "COMMITTED" and first["account"]["evaluating"]
    assert retry["account"]["outcome"] == "IN_PROGRESS" and retry["phase"] == "COMPLETE"


def test_audit_exposes_a_whole_late_batch_even_without_account_points(tmp_path):
    from finscope_market_data.paper import minute_poll, minute_review

    now = START + timedelta(seconds=20)
    stale = START - timedelta(minutes=5)
    lab = PaperLab(tmp_path / "lab.db", lambda: None)
    with lab.db() as db:
        minute_poll.start(db, now)
        minute_poll.stage(db, now, now, "FETCHING", requested=2)
        minute_poll.stage(db, now, now, "EVALUATING", latest=stale.isoformat(), received=2, current_quotes=0)
        minute_poll.quote_gaps(db, now, {"A", "B"}, {"A": stale, "B": stale}, set(), set())
        minute_poll.account_attempt(db, now, 1, (minute_poll.AccountOutcome.NO_FRESH_BAR, stale), now)
        minute_poll.stage(db, now, now, "COMPLETE")
        audit = minute_review.review(db, as_of=now)
        assert list(db.execute("SELECT count(*) FROM paper_minute_poll_gap WHERE outcome='LATE_BAR'"))[0][0] == 2
    last = audit["slots"][-1]
    assert last["at"] == "10:00" and last["lateBatches"] == 1
    assert last["decision"] is None and last["batch"]["current"] == 0
    assert last["batch"]["account"]["outcome"] == "NO_FRESH_BAR"
    assert minute_poll.expected_bar(START.replace(hour=13, minute=5, second=2)) is None
    assert minute_poll.expected_bar(START.replace(hour=13, minute=5, second=3)) == START.replace(hour=13, minute=5)


@pytest.mark.asyncio
async def test_replay_manual_deployment_and_paired_forward_evidence(tmp_path, monkeypatch):
    from finscope_market_data.models import StockSymbol, MinutePriceBar
    from finscope_market_data.paper import lab as module

    now = START + timedelta(seconds=10)
    symbol = StockSymbol(code="600000", market="SH")
    samples = []
    def add(t, price):
        samples.append(MinutePriceBar(symbol=symbol, observed_at=t, frequency_minutes=5,
                                      open=price, close=price, high=price+.02, low=price-.02, volume=200000))
    for i in range(6):
        add(START-timedelta(minutes=25-i*5),10+i*.1)

    async def fetch(*args, **kwargs):
        return SimpleNamespace(data=samples, source_code="TEST_QUOTES", quality_status="FRESH_PRIMARY", retrieved_at=now)
    monkeypatch.setattr(module, "stamp", lambda:now)
    lab = PaperLab(tmp_path/"paper.db", lambda:SimpleNamespace(fetch=fetch))
    base = Research(rule=RULE, capital=10000,pool="DISCOVERY",codes=["600000"],source="run 1",origin="test")
    parent = (await lab.research(base))["id"]
    assert await lab.research(base) == {"id":parent}
    assert not lab.catalog()[0]["book"]
    child = base.model_copy(deep=True)
    child.parent = parent
    child.rule.terms[0].weight = -1
    version = (await lab.research(child, auto_start=True))["id"]
    started = lab.catalog()[0]["started"]
    assert started and await lab.research(child, auto_start=True) == {"id": version}
    assert lab.catalog()[0]["started"] == started
    for i in range(1,5):
        end = START+timedelta(minutes=i*5)
        now = end+timedelta(seconds=10)
        add(end,10.5+i*.15)
        await lab.tick()
        await lab.tick()  # same observed bar after restart or retry
    detail = lab.detail(version,"")
    assert len(detail["points"]) == 4 and len(detail["daily"]) == 1
    assert detail["book"]["fills"] == 0 and detail["book"]["control"]["fills"] == 1
    assert detail["daily"][0]["control"] != detail["daily"][0]["equity"]
    from finscope_market_data.paper import decision_inputs
    from finscope_market_data.paper.engine import score
    with lab.db() as db:
        captured = decision_inputs.read(db, version, detail["points"][0]["at"], detail["points"][-1]["at"])
        from zlib import decompress
        import json
        payload = db.execute("SELECT payload FROM paper_decision_input WHERE id=? ORDER BY at DESC LIMIT 1", (version,)).fetchone()[0]
        assert json.loads(decompress(payload))["sources"]["600000"]["source_code"] == "TEST_QUOTES"
    assert len(captured) == 4
    for point in detail["points"]:
        window, ready, universe = captured[point["at"]]
        assert universe == ["600000"]
        assert score(child.rule, window["600000"]) == point["scores"]["600000"]
        assert ready == datetime.fromisoformat(point["at"]) + timedelta(seconds=10)
    assert lab.detail(parent,"")["book"] is None
    review = module.Review(at=detail["points"][-1]["at"],model="test",text="样本不足")
    lab.save_review(version, review)
    assert lab.detail(version,"")["review"]["at"] == review.at
    now += timedelta(minutes=10)
    await lab.tick()
    assert lab.catalog()[0]["status"] == "行情缺失或延迟，等待同步"


def test_reviews_use_observed_day_and_retry_missing_closes(tmp_path, monkeypatch):
    from finscope_market_data.paper import lab as module

    lab = PaperLab(tmp_path/"review.db", lambda:None)
    spec = Research(rule=RULE,pool="WATCHLIST",source="snapshot",capital=10000,codes=["600000"],origin="test")
    day1 = START.replace(hour=15)
    day2 = day1 + timedelta(days=1)
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'v',?,'{}','now')",(spec.model_dump_json(),))
        for t, equity in [(day1, 10100), (day2, 10000)]:
            point = dict(at=t.isoformat(),equity=equity,benchmark=10005,cash=100,holdings={"600000":100},
                         events=[dict(code="600000",side="SELL",action="未成交",reason="T+1"),
                                 dict(code="600000",side="BUY",action="成交",reason="入场",quantity=100,fee=5)])
            db.execute("INSERT INTO paper_point VALUES(1,?,?)",(point["at"],module.dumps(point)))
    monkeypatch.setattr(module, "stamp", lambda:day2)
    assert lab.pending_reviews() == [{"id":1,"day":day1.date().isoformat()}]
    monkeypatch.setattr(module, "stamp", lambda:day2+timedelta(minutes=10))
    assert len(lab.pending_reviews()) == 2
    summary = lab.detail(1,day2.date().isoformat())["daySummary"]
    assert (summary["pnl"],summary["fills"],summary["fees"]) == (-100,1,5)
    lab.save_review(1,module.Review(at=day2.isoformat(),text="收盘复盘",model="test"))
    assert lab.detail(1,day1.date().isoformat())["review"] is None
    assert lab.pending_reviews() == [{"id":1,"day":day1.date().isoformat()}]


def test_detail_displays_existing_full_and_partial_target_fills_without_rewriting_them(tmp_path):
    from finscope_market_data.paper.lab import dumps

    lab = PaperLab(tmp_path / "lab.db", lambda: None)
    spec = Research(rule=RULE, pool="WATCHLIST", source="snapshot", capital=10000, codes=["600000"], origin="test")
    day = START.date().isoformat()
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'target-fills',?,'{}',?)", (spec.model_dump_json(), START.isoformat()))
        events = [dict(code="600000", side="BUY", action="成交", fillStatus=status, quantity=100,
                       quantityRequested=100+remaining, quantityRemaining=remaining, fee=5, available=START.isoformat(), price=10)
                  for status, remaining in (("FILLED", 0), ("PARTIAL", 100))]
        point = dict(at=START.isoformat(), equity=9990, benchmark=10000, cash=7990, holdings={"600000": 200}, events=events)
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (point["at"], dumps(point)))
    result = lab.detail(1, day)
    assert result["daySummary"]["fills"] == 2
    assert result["daySummary"]["fees"] == 10
    assert [e["reason"] for e in result["points"][0]["events"]] == ["目标权重委托全部成交", "目标权重委托部分成交"]
    with lab.db() as db:
        assert db.execute("SELECT point FROM paper_point WHERE id=1").fetchone()[0] == dumps(point)


def test_weekly_health_tracks_whole_missing_days_pause_and_lunch(tmp_path):
    lab = PaperLab(tmp_path / "lab.db", lambda: None)
    now = START + timedelta(days=4, minutes=7)
    account = dict(started=START.isoformat(), lifecycle="RUNNING",
                   book='{"resumedAt":"2026-11-27T09:40:00+08:00"}')
    with lab.db() as db:
        db.execute("INSERT INTO paper_run_interval VALUES(?,?,?)",
                   (1, START.isoformat(), "2026-11-24T15:06:00+08:00"))
        db.execute("INSERT INTO paper_point VALUES(1,?,'{}')", ("2026-11-27T10:00:00+08:00",))
        health = lab.execution_health(db, 1, account, now)
    assert health["executed"] == 1 and health["due"] == 4
    assert "10:05" not in health["missingTimes"]
    assert [d["date"] for d in health["days"]] == ["2026-11-27", "2026-11-24", "2026-11-23"]
    assert health["days"][1]["missed"] == 48


def test_cached_comparison_uses_close_only_risk_without_changing_frozen_history(tmp_path):
    import json
    lab = PaperLab(tmp_path/"lab.db", lambda:None)
    spec = Research(rule=RULE,pool="WATCHLIST",source="snapshot",capital=10000,codes=["600000"],origin="test")
    curve = [dict(at="2026-11-23T15:00",equity=10000,benchmark=10000),
             dict(at="2026-11-24T11:00",equity=9000,benchmark=10000)]
    old = dict(curve=curve,fees=0,comparison=dict(version=1,performance=dict(maxDrawdown=.1)))
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'base',?,?,'now')",(spec.model_dump_json(),json.dumps(dict(curve=curve,fees=0))))
        db.execute("INSERT INTO paper_version VALUES(2,'change',?,?,'now')",(spec.model_dump_json(),json.dumps(old)))
    refreshed = lab.detail(2,"")["history"]["comparison"]["performance"]
    assert refreshed["closeDays"] == 1 and refreshed["maxDrawdown"] == 0
    assert refreshed["netReturn"] == pytest.approx(-.1)
    with lab.db() as db:
        assert json.loads(db.execute("SELECT history FROM paper_version WHERE id=2").fetchone()[0]) == old


@pytest.mark.asyncio
async def test_exchange_hours_hold_idle_assertion_only_while_needed(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    from finscope_market_data.paper import minute_poll

    opening = START.replace(hour=9, minute=15)
    assert minute_poll.awake_seconds(opening - timedelta(seconds=1)) == 0
    assert minute_poll.awake_seconds(opening) == 6 * 3600 + 15 * 60
    assert minute_poll.awake_seconds(opening.replace(hour=15, minute=30)) == 0
    assert minute_poll.awake_seconds(opening + timedelta(days=5)) == 0
    assert minute_poll.awake_seconds(opening.replace(month=10, day=1)) == 0
    tail = opening.replace(hour=13, minute=0)
    assert minute_poll.system_guard_seconds(tail - timedelta(seconds=1)) == 0
    assert minute_poll.system_guard_seconds(tail) == 127 * 60
    assert minute_poll.system_guard_seconds(tail.replace(hour=14, minute=45)) == 22 * 60
    assert minute_poll.system_guard_seconds(tail.replace(hour=15, minute=7)) == 0
    assert minute_poll.system_guard_seconds(tail + timedelta(days=5)) == 0
    assert minute_poll.system_guard_seconds(tail.replace(month=10, day=1)) == 0
    stop = asyncio.Event()
    process = Mock(returncode=None, wait=AsyncMock())
    async def start_process(*args):
        stop.set()
        return process
    spawn = AsyncMock(side_effect=start_process)
    monkeypatch.setattr(minute_poll.sys, "platform", "darwin")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    await minute_poll.guard_trading_hours(stop, lambda: opening)
    assert spawn.await_args.args[:4] == ("/usr/bin/caffeinate", "-i", "-t", "22500")
    process.terminate.assert_called_once()
    process.wait.assert_awaited_once()


@pytest.mark.asyncio
async def test_close_poll_preserves_valuation_and_restart_requires_real_close_point(tmp_path):
    import json
    from finscope_market_data.paper import minute_poll

    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    close = START.replace(hour=15)
    spec = Research(rule=RULE, pool="WATCHLIST", source="snapshot", capital=10000, codes=["600000"], origin="test")
    with lab.db() as db:
        for version, stale, point in [(1, [], True), (2, ["600000"], True), (3, [], False)]:
            book = dict(new_book(10000), last=close.isoformat(), stale=stale)
            db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}','now')", (version, str(version), spec.model_dump_json()))
            db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,?,?,?)",
                       (version, START.isoformat(), json.dumps(book), minute_poll.WAITING_QUOTES))
            if point:
                db.execute("INSERT INTO paper_point VALUES(?,?,'{}')", (version, close.isoformat()))
        row = db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v ON a.id=v.id WHERE a.id=1").fetchone()
    assert await lab.update_account(row, {}, close + timedelta(minutes=6)) == (minute_poll.AccountOutcome.ALREADY_PROCESSED, close)
    with lab.db() as db:
        minute_poll.reconcile_closed(db, close + timedelta(hours=2))
        statuses = dict(db.execute("SELECT id,status FROM paper_account"))
        assert statuses == {1: minute_poll.CLOSED, 2: minute_poll.CLOSED_STALE, 3: minute_poll.WAITING_QUOTES}
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 2


def test_ranked_order_checks_minimum_before_using_slot_and_keeps_original_rank_limit():
    from finscope_market_data.paper.engine import ENGINE, EntryAllocation, RANKED_ENGINE

    quotes = {code: bars(prices)["600000"] for code, prices in [
        ("688001", [8, 9, 10]), ("600002", [9, 9.5, 10]), ("600003", [9, 9.1, 9.2])]}
    allocation = EntryAllocation(1, 2, 1.)
    # A 200-share order is just beyond budget after slippage and minimum commission.
    book = new_book(2005)
    point = advance(book, RULE, quotes, START, START, 2005, entry_allocation=allocation)
    assert point["entryCashBlocks"] == {"688001": {"budget": 2005., "minimum": 2006.}}
    assert point["rankedEngine"] == RANKED_ENGINE
    assert [(order["code"], order["rank"]) for order in book["pending"]] == [("600002", 2)]
    restricted = new_book(2005)
    advance(restricted, RULE, quotes, START, START, 2005)
    assert not restricted["pending"]
    original = new_book(2005)
    advance(original, RULE, quotes, START, START, 2005, ranked_engine=ENGINE)
    assert original["pending"][0]["code"] == "688001"


def test_ranked_buys_reserve_cash_for_waiting_and_new_orders():
    from finscope_market_data.paper.engine import EntryAllocation

    quotes = {code: bars([9, 9.5, 10])["600000"] for code in ("600001", "600002", "600003")}
    book = new_book(3600)
    book["pending"] = [dict(code="600009", side="BUY", available=START.isoformat(), budget=1600)]
    point = advance(book, RULE, quotes, START, START, 3600, entry_allocation=EntryAllocation(4, 3, .4))
    assert [(e["code"], e["budget"]) for e in point["events"]] == [("600001", 1440.)]
    assert point["entryCashBlocks"]["600002"] == {"budget": 560., "minimum": 1005.5}
    assert book["cash"] == 3600


@pytest.mark.parametrize("hour,minute,second,valid", [
    (11, 25, 0, True), (11, 25, 1, False), (11, 30, 0, False),
    (12, 54, 59, False), (12, 55, 0, True), (14, 55, 0, True),
    (14, 55, 1, False), (15, 0, 0, False),
])
def test_ranked_orders_need_a_full_matching_bar_before_expiry(hour, minute, second, valid):
    at = START.replace(hour=hour, minute=minute, second=second)
    book = new_book(10000)
    point = advance(book, RULE, bars([9, 9.5, 10]), START, at, 10000)
    assert bool(book["pending"]) is valid
    assert bool(point["events"]) is valid
    if not valid:
        assert point["orderWindowBlocks"] == ["600000"]
        assert "没有完整的五分钟" in point["reason"]


def test_paired_publication_crossing_lunch_deadline_removes_only_new_orders():
    from finscope_market_data.paper.engine import synchronize_signals

    book = new_book(10000)
    at = START.replace(hour=11, minute=25)
    point = advance(book, RULE, bars([9, 9.5, 10]), at, at, 10000)
    assert book["pending"]
    point["events"].insert(0, {"action": "成交", "code": "600900"})
    synchronize_signals(book, point, at + timedelta(seconds=1))
    assert book["pending"] == []
    assert point["events"] == [{"action": "成交", "code": "600900"}]
    assert point["orderWindowBlocks"] == ["600000"]
