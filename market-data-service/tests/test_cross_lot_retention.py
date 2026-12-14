from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_live, cross_lot_retention
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.engine import SHANGHAI, new_book

CLOSE = datetime(2026, 12, 1, 15, tzinfo=SHANGHAI)
OPEN = datetime(2026, 12, 2, 9, 35, tzinfo=SHANGHAI)
CODE = "601179"


def planned(*, rule=cross_lot_retention.RULE, cap=.30, exposure=.9, stale=False):
    book = new_book(10000)
    book.update(cash=8000, positions={CODE: {"lots": [["2026-11-30", 200]], "cost": 2000}})
    book["positions"][CODE]["price"] = 10.
    cross_live.settle(book, {} if stale else {CODE: SimpleNamespace(close=10.)}, CLOSE, 10000, 100.)
    plan = RankedTargets(ranked=[CODE], slots=3, exposure=exposure, maxWeight=cap, openingPolicy=rule)
    runtime = SimpleNamespace(decide_cross_section=lambda *a, **kw: plan)
    cross_live.prepare_orders(book, {}, {}, str(CLOSE.date()), OPEN.date(), runtime, 10000, lambda: CLOSE,
                              CLOSE, target_aware=True, portfolio_aware=True)
    return book


def bar(price):
    return SimpleNamespace(open=price, low=price - .1, high=price + .1, volume=100000)


def match(book, price=10.1, **others):
    return cross_live.match_weight_open(book, {CODE: bar(price), **others}, OPEN, OPEN, 10000)


def test_only_opted_in_unchanged_close_keeps_shares_without_phantom_order_or_fee():
    original = planned(rule=None)
    revised = planned()
    assert original["crossTargets"] == revised["crossTargets"] == {CODE: .2}
    assert "lotRetention" not in original["crossAllocation"]
    execution = match(original)
    assert execution["events"][0]["quantity"] == 100
    assert "lotDecisions" not in execution and original["fees"] > 5
    point = match(revised)
    assert point["events"] == [] and point["cash"] == 8000 and point["equity"] == 10020
    assert point["holdings"] == {CODE: 200} and revised["fees"] == revised["fills"] == 0
    record, = point["lotDecisions"]
    assert record["planned"] == 100 and record["retained"] and record["close"] == 10.
    assert "lotDecisions" not in revised and revised["crossPlan"]["consumed"]


@pytest.mark.parametrize("option,reason", [
    ({"cap": .2}, "单股"), ({"exposure": .2}, "总仓位"), ({"cap": .19}, "目标已调整"),
])
def test_caps_and_changed_targets_still_sell(option, reason):
    point = match(planned(**option))
    assert reason in point["lotDecisions"][0]["reason"]
    assert not point["lotDecisions"][0]["retained"] and point["events"][0]["quantity"] == 100


def test_never_displace_a_buy_or_spend_a_receivable_or_rely_on_an_unknown_opening():
    for quoted in (True, False):
        book = planned(exposure=1., cap=.8)
        book["crossTargets"]["600002"] = .8
        point = match(book, **({"600002": bar(80.1)} if quoted else {}))
        assert ("现金" if quoted else "报价") in point["lotDecisions"][0]["reason"]
        assert point["events"][0]["side"] == "SELL" and point["events"][0]["quantity"] == 100
        assert point["events"][1]["fillStatus"] == ("FILLED" if quoted else "UNFILLED")
    book = planned(exposure=1., cap=.8)
    book.update(cash=5000, dividendReceivable=3000)
    book["crossTargets"]["600002"] = .6
    assert "现金" in match(book, 10.3, **{"600002": bar(60.)})["lotDecisions"][0]["reason"]


def test_exits_explicit_profit_reductions_and_retries_take_priority():
    book = planned()
    book["crossTargets"] = {}
    assert match(book)["events"][0]["quantity"] == 200
    book = planned()
    book["crossAllocation"]["profitReductions"] = {CODE: 100}
    assert match(book)["events"][0]["quantity"] == 100
    book = planned()
    book["crossPlan"]["remaining"] = {CODE: "SELL"}
    assert match(book)["events"][0]["quantity"] == 100
    assert match(planned(stale=True))["events"][0]["quantity"] == 100
    assert not match(planned(), 9.9)["events"]


def test_frozen_lots_t_plus_one_and_proportional_commission_are_not_silently_skipped():
    book = planned()
    book["positions"][CODE]["lots"] = [["2026-12-02", 200]]
    point = match(book)
    assert not point["lotDecisions"][0]["retained"] and "T+1" in point["events"][0]["reason"]
    book = planned()
    book.update(cash=160000)
    point = match(book, 202.)
    assert "按比例" in point["lotDecisions"][0]["reason"] and point["events"][0]["fee"] > 5
    book = planned()
    book["positions"][CODE]["lots"] = [["2026-11-30", 300]]
    assert "持股变化" in match(book)["lotDecisions"][0]["reason"]
