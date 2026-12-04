from datetime import datetime
from types import SimpleNamespace


import pytest

from finscope_market_data.paper import cross_live
from finscope_market_data.paper.engine import new_book


def at(value):
    return datetime.fromisoformat(value + "+08:00")


def test_close_can_freeze_next_session_only():
    end = at("2026-12-03T15:00:00")
    opening = at("2026-12-04T09:30:00")
    model = SimpleNamespace(decide_cross_section=lambda *a: {"600000": .9})
    raw = {"600000": SimpleNamespace(close=18.)}
    book = new_book(10000)

    late = cross_live.prepare_orders(book, {"600000": {}}, raw, "2026-12-03", opening.date(),
                                     model, 10000, lambda: opening, end)
    assert late is False and not book["pending"]
    published = at("2026-12-03T20:00:00")
    assert cross_live.prepare_orders(book, {"600000": {}}, raw, "2026-12-03", opening.date(),
                                     model, 10000, lambda: published, end)
    [order] = book["pending"]
    assert order["frozenAt"] == published.isoformat()
    assert order["available"] == opening.isoformat()
    assert book["last"] is None
    assert cross_live.plan_valid(book, at("2026-12-04T09:35:00"))
    assert not cross_live.plan_valid(book, at("2026-12-07T09:35:00"))


def test_omitted_position_only_exits_when_raw_mark_is_present():
    end = at("2026-12-03T15:00:00")
    target = at("2026-12-04T09:30:00").date()
    model = SimpleNamespace(decide_cross_section=lambda *a: {})
    book = new_book(10000)
    book["positions"] = {"600000": dict(price=15., lots=[["2026-12-03", 100]], cost=1500.)}
    close = lambda: at("2026-12-03T20:00:00")
    cross_live.prepare_orders(book, {}, {}, "2026-12-03", target, model, 10000, close, end)
    assert not book["pending"]
    cross_live.prepare_orders(book, {}, {"600000":SimpleNamespace(close=15.)}, "2026-12-03",
                              target, model, 10000, close, end)
    [order] = book["pending"]
    assert order["side"] == "SELL"


@pytest.mark.asyncio
async def test_valuation_checks_dividend_on_non_rebalance_day(monkeypatch):
    from datetime import date
    import json
    from types import SimpleNamespace
    from finscope_market_data.paper import cross_live as live

    day = date(2026, 12, 3)
    monkeypatch.setattr(live, "previous_session", lambda *_: day)

    async def events(code, start, end):
        assert (code, start, end) == ("600001", str(day), str(day))
        return [dict(ex_date=str(day), pay_date=str(day), dividend_per_share=1., per_share_bonus=0.)]

    book = dict(positions={"600001": dict(lots=[["2026-12-01", 100]], price=10.)}, cash=0,
                crossPeriod="week-model", pending=[])
    row = dict(id=1, started="2026-12-01T15:00:00+08:00", book=json.dumps(book))
    stamp = datetime.fromisoformat("2026-12-03T17:00:00+08:00")
    refreshed = await live.closing_rights(SimpleNamespace(action_events=events), [row], stamp)
    assert refreshed[1]["cash"] == 100
    assert json.loads(row["book"])["cash"] == 0


def test_unconsumed_weight_plan_is_retried_once_without_a_pending_order():
    from datetime import date

    book = new_book(10000)
    cross_live.freeze_weights(book, {"600001": .9}, "2026-12-03", date(2026, 12, 4),
                              at("2026-12-03T18:00:00"))
    assert not book["pending"]
    missed = cross_live.expire_weight_plan(book, "2026-12-04", date(2026, 12, 7),
                                         at("2026-12-04T18:00:00"))
    assert len(missed) == 1 and missed[0]["fillStatus"] == "UNFILLED"
    assert book["crossPlan"]["day"] == "2026-12-07"
    assert book["crossPlan"]["retryAttempt"]
    assert not cross_live.expire_weight_plan(book, "2026-12-04", date(2026, 12, 7),
                                            at("2026-12-04T18:05:00"))
    assert cross_live.expire_weight_plan(book, "2026-12-07", date(2026, 12, 8),
                                        at("2026-12-07T18:00:00"))
    assert book["crossPlan"]["consumed"]
    assert book["lastMissedTargetPlan"]["retried"] is None


@pytest.mark.asyncio
async def test_closing_reconciles_old_receivable_for_sold_stock_once(monkeypatch):
    from datetime import date
    import json

    now = date(2026, 12, 4)
    monkeypatch.setattr(cross_live, "previous_session", lambda *_: now)

    async def events(code, start, end):
        assert (code, start, end) == ("600001", "2026-11-09", "2026-11-09")
        return [dict(ex_date=start, pay_date="2026-12-04", dividend_per_share=.5, per_share_bonus=0.)]

    book = new_book(10000)
    book["entitlements"] = {"2026-11-09/600001": dict(day="2026-11-09", code="600001", shares=100,
                                                    verified=False, profile={})}
    row = dict(id=1, started="2026-11-06T18:00:00+08:00", book=json.dumps(book))
    provider = SimpleNamespace(action_events=events)
    refreshed = await cross_live.closing_rights(provider, [row], at("2026-12-04T18:00:00"))
    assert refreshed[1]["cash"] == 10050
    assert refreshed[1]["dividendReceivable"] == 0
    row["book"] = json.dumps(refreshed[1])
    assert not await cross_live.closing_rights(provider, [row], at("2026-12-04T18:05:00"))
