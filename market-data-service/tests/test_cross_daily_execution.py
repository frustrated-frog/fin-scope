from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper.cross_daily_execution import match_open
from finscope_market_data.paper.engine import SHANGHAI, new_book


@pytest.mark.parametrize("event", [True, False])
def test_daily_research_supplements_held_dates_once_and_preserves_unknown_terms(tmp_path, monkeypatch, event):
    from finscope_market_data.paper.cross_daily_execution import ResearchActions
    from finscope_market_data.providers.baostock_actions import BaostockActionProvider

    days = ["2026-12-01", "2026-12-02"]
    calls = []

    def fetch(self, symbol, first, last):
        calls.append(symbol)
        return dict(instrumentCode=symbol, fromDate=str(first), throughDate=str(last), status="COVERED",
                    source=self.source, exDates=[days[0]] if event else [])

    monkeypatch.setattr(BaostockActionProvider, "fetch", fetch)
    lab = SimpleNamespace(path=tmp_path / "paper.db", index_store=SimpleNamespace(load_scoped=lambda *_: None))
    review = ResearchActions(lab, days, max_symbols=1)
    assert review("600001", days[0]) == (None if event else [])
    assert review("600001", days[1]) == []
    assert review("600002", days[0]) is None
    assert review("600002", days[0]) is None
    assert ("2026-12-01/600001" in review.unresolved) == event
    # A missing dividend detail allows the existing provider one partial-response retry.
    expected = ["600001.SH"] * (2 if event else 1)
    assert calls == expected
    cached = ResearchActions(lab, days, budget_seconds=0)
    assert cached("600001", days[1]) == []
    assert cached("600002", days[1]) is None and calls == expected


@pytest.mark.parametrize("amount,bonus,resolved", [(.1684, 0., True), (.168, 0., False), (.1684, .2, False)])
def test_daily_research_only_completes_matching_cash_payments(tmp_path, monkeypatch, amount, bonus, resolved):
    from finscope_market_data.paper.cross_daily_execution import DailyTape, ResearchActions
    from finscope_market_data.providers.baostock_actions import BaostockActionProvider

    code, day, payday = "601328", "2026-07-10", "2026-07-13"
    days = [day, payday]
    original = dict(ex_date=day, dividend_per_share=.1684, per_share_bonus=bonus, currency="CNY")
    calls = []

    def fetch(self, symbol, first, last):
        calls.append(symbol)
        detail = dict(ex_date=day, dividend_per_share=amount, per_share_bonus=0., pay_date=payday)
        return dict(instrumentCode=symbol, fromDate=str(first), throughDate=str(last), status="COVERED",
                    source=self.source, exDates=[day], dividends=[detail])

    monkeypatch.setattr(BaostockActionProvider, "fetch", fetch)
    lab = SimpleNamespace(path=tmp_path / "paper.db", index_store=SimpleNamespace(load_scoped=lambda *_: None))
    review = ResearchActions(lab, days)
    tape = DailyTape(tmp_path, days, {}, local_only=True, action_review=review)
    tape.rights[code] = [(day, payday, [original], set())]
    review.tape.rights[code] = [(day, payday, [original.copy()], set())]
    for _ in range(2):
        result = tape.actions(code, day)
        assert result == [dict(original, pay_date=payday) if resolved else original]
    assert "pay_date" not in original and calls == ["601328.SH"]
    assert (f"{day}/{code}" in review.confirmed) == resolved
    assert (f"{day}/{code}" in review.unresolved) != resolved


def test_daily_open_uses_previous_volume_and_open_only():
    end = datetime(2026, 9, 1, 9, 35, tzinfo=SHANGHAI)
    at = end.replace(minute=30).isoformat()
    book = new_book(20000.)
    book["pending"] = [dict(code="600001", side="BUY", available=at, budget=10000.),
                       dict(code="600002", side="BUY", available=at, budget=10000.),
                       dict(code="600003", side="BUY", available=at, budget=10000.)]
    raw = {"600001": SimpleNamespace(open=10., reference=10., prior_volume=30000, name="样本"),
           "600002": SimpleNamespace(open=11., reference=10., prior_volume=100000, name="涨停样本")}
    result = match_open(book, raw, end, end, 20000.)
    first, second, third = result["events"]
    assert first["quantity"] == 300
    assert first["price"] == pytest.approx(10.005)
    assert first["fee"] == 5
    assert second["reason"] == "开盘触及不利方向的估算涨跌停"
    assert third["reason"] == "缺少未复权日线开盘"
    book["pending"] = [dict(code="600001", side="SELL", available=at, budget=10000.)]
    assert match_open(book, raw, end, end, 20000.)["events"][0]["reason"] == "T+1 限制，可卖股数为零"
    assert book["positions"]["600001"]["price"] == 10.


def test_target_allocation_pools_odd_lots_and_retries_only_partial_targets():
    from finscope_market_data.paper.cross_daily_execution import match_targets

    end = datetime(2026, 9, 1, 9, 35, tzinfo=SHANGHAI)
    book = new_book(10000.)
    prices = {
        "600001": SimpleNamespace(open=55., reference=55., prior_volume=30000, name="甲"),
        "600002": SimpleNamespace(open=40., reference=40., prior_volume=30000, name="乙"),
    }
    events, remaining = match_targets(book, {"600001": .5, "600002": .5}, prices, end, None)
    assert {event["code"] for event in events} == set(prices)
    assert remaining == {}
    assert all(event["fillStatus"] == "FILLED" for event in events)
    assert sum(pos["price"] * sum(q for _, q in pos["lots"]) for pos in book["positions"].values()) == 9500

    book = new_book(10000.)
    second = datetime(2026, 9, 2, 9, 35, tzinfo=SHANGHAI)
    bar = SimpleNamespace(open=10., reference=10., prior_volume=10000, name="甲")
    events, remaining = match_targets(book, {"600001": .95}, {"600001": bar}, end, None)
    assert events[0]["quantityRequested"] == 900
    assert events[0]["quantityRemaining"] == 800
    assert events[0]["fillStatus"] == "PARTIAL"
    bar.prior_volume = 500000
    events, remaining = match_targets(book, {"600001": .95, "600002": .04}, {"600001": bar}, second, remaining)
    assert [event["code"] for event in events] == ["600001"]
    assert events[0]["fillStatus"] == "FILLED"
    assert remaining == {}
