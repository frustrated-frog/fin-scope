from datetime import datetime
from types import SimpleNamespace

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
