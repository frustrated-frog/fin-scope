import asyncio
from collections import Counter
from datetime import datetime
from types import SimpleNamespace as NS
from finscope_market_data.paper import alpha_research_accounts as m
from finscope_market_data.paper.alpha_replay import plan_orders
from finscope_market_data.paper.alpha_daily import get
from finscope_market_data.paper.engine import new_book


def test_independent_enrollment_matching_cash_and_no_late_fill(tmp_path, monkeypatch):
    day = "2026-12-03"
    now = datetime.fromisoformat(day + "T09:36:00+08:00")
    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return now

    monkeypatch.setattr(m, "datetime", Clock)
    ledger = m.enroll(tmp_path, now.replace(day=2))
    assert m.enroll(tmp_path, now) == ledger
    assert ledger["first"] == day
    block = dict(age=0, book=new_book(10000), orders=[
        dict(code="600001", name="甲", sector="设备", side="BUY", budget=3333, note="企稳", available=day+"T09:30")])
    ledger["plans"][day] = dict(day=day, frozen="2026-12-02T21:20", accounts={
        "rev2": block, "event": dict(block, orders=[])})
    class Feed:
        calls = 0
        async def collect(self, codes, now, clock):
            self.calls += 1
            return {"600001": NS(observed_at=now.replace(minute=35), volume=100000, open=9, high=10, low=8)}, {}
    feed = Feed()
    feed.opening_feed = feed
    asyncio.run(m.opening(tmp_path, ledger, feed, now.replace(minute=40)))
    assert not feed.calls
    for _ in range(2):
        asyncio.run(m.opening(tmp_path, ledger, feed, now))
    assert feed.calls == 1
    assert ledger["books"]["event"]["cash"] == 10000
    assert get(tmp_path/m.FILE)["books"]["rev2"]["fills"] == 1
    panel = NS(days=["2026-12-02", day, "2026-12-04"], index={d:dict(close=100) for d in ("2026-12-02",day,"2026-12-04")})
    for date in [day, "2026-12-04", "2026-12-04"]:
        m.settle(ledger, panel, NS(close=lambda c,d: 3 if d==day else None), date)
    assert ledger["curve"][-1]["rev2Halt"]
    assert ledger["curve"][-1]["rev2Stale"] == ["600001"]
    assert len(ledger["curve"]) == 2 and ledger["plans"]["2026-12-04"]["status"].startswith("漏跑")


def test_reversal_exits_on_second_session_event_exits_on_withdrawal_and_halt():
    book = new_book(10000)
    book["positions"]["600001"] = dict(start=0, mark=10, entry=10, sector="设备")
    def orders(age, key, weak=False, halted=False):
        return plan_orders(book, [("600002", "设备", "企稳")], key, age, 10000, m.DURATION[key], m.RISK_STOP,
                           lambda *_: weak, halted, NS(close=lambda *_: 10), "d0", "d1", {}, Counter())
    assert orders(1, "rev2") == []
    assert [r["side"] for r in orders(2, "rev2")] == ["SELL", "BUY"]
    assert orders(1, "event", weak=True)[0]["note"] == "行业或事件条件失效"
    assert [r["side"] for r in orders(1, "event", halted=True)] == ["SELL"]
