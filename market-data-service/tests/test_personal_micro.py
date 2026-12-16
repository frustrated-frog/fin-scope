from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_live, personal_micro
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.personal_profile import PersonalRuntime, Profile

DAY = "2026-12-14"
OPEN = datetime.fromisoformat("2026-12-15T09:35:00+08:00")
CODE = "600001"


def book_for(shares, weight, *, cap=.3, exposure=.9, original=False):
    book = new_book(10000)
    book["cash"] -= shares * 10
    if shares:
        book["positions"][CODE] = dict(lots=[[DAY, shares]], price=10., cost=shares * 10)
    close = datetime.fromisoformat(DAY + "T15:00:00+08:00")
    bars = {CODE: SimpleNamespace(close=10.)}
    cross_live.settle(book, bars, close, 10000, 100.)
    decision = {CODE: weight} if weight else {}
    stub = SimpleNamespace(decide_cross_section=lambda *a, **kw: decision)
    runtime = (PersonalRuntime if original else personal_micro.CostRuntime)(stub, Profile(maxWeight=cap))
    weights, policy = cross_live.decide_portfolio(book, {CODE: {}}, DAY, runtime, 10000, close, False, bars, None)
    cross_live.activate_allocation(book, {CODE: {}}, weights, policy)
    if (policy or {}).get("personalCost"):
        policy["personalCost"]["exposure"] = exposure
    return book, weights


def match(book, weights, price=10., retry=None):
    bars = {CODE: SimpleNamespace(open=price, high=price + .1, low=price - .1, volume=100000)}
    events, _ = cross_live.match_targets(book, weights, bars, OPEN, retry)
    return events


def test_opt_in_only_first_match_and_threshold_inclusive():
    for original, retry, price, skip in [(True, None, 10., False), (False, {CODE: "BUY"}, 10., False),
                                         (False, None, 10., True), (False, None, 10.01, False)]:
        book, weights = book_for(100, .21, original=original)
        events = match(book, weights, price, retry)
        assert bool(events) != skip and book["fees"] == (0. if skip else 5.)
        if original or retry:
            assert "lotDecisions" not in book
        else:
            record, = book["lotDecisions"]
            assert record["retained"] == skip and record["side"] == "ADD" and record["planned"] == 100


def test_entries_full_exits_and_intentional_reductions_are_untouched():
    for shares, target in [(0, .1), (100, 0), (200, .1)]:
        book, weights = book_for(shares, target)
        event, = match(book, weights)
        assert event["quantity"] == 100
        if shares == 200:
            assert "目标已调整" in book["lotDecisions"][0]["reason"]
        else:
            assert "lotDecisions" not in book


@pytest.mark.parametrize("case,reason", [
    ("passive", "略过"), ("cap", "单股"), ("exposure", "总仓位"), ("frozen", "可售不足"),
    ("gap", "报价不全"), ("change", "持股"), ("forced", "风控"),
])
def test_passive_sells_cannot_override_existing_constraints(case, reason):
    book, weights = book_for(200, .2, cap=.2 if case == "cap" else .3, exposure=.2 if case == "exposure" else .9)
    if case == "gap":
        weights["600002"] = .1
    if case == "frozen":
        book["positions"][CODE]["lots"][0][0] = str(OPEN.date())
    if case == "change":
        book["crossAllocation"]["personalCost"]["positions"][CODE]["shares"] = 100
    if case == "forced":
        book["crossAllocation"]["profitReductions"] = {CODE: 100}
    # Opening rises from 9.90 to 10.00. A 19.8% unchanged target now rounds down one lot.
    weights[CODE] = .198
    entry = book["crossAllocation"]["personalCost"]["positions"][CODE]
    entry.update(weight=.198, target=.198)
    events = match(book, weights)
    assert bool(events) == (case != "passive")
    record, = book["lotDecisions"]
    assert reason in record["reason"] and record["retained"] == (case == "passive")


def test_no_stacking_or_use_after_frozen_day():
    book, weights = book_for(100, .2)
    book["crossAllocation"]["personalCost"]["day"] = "2026-12-11"
    with pytest.raises(ValueError, match="交易日"):
        match(book, weights)
    plan = RankedTargets(ranked=[CODE], slots=2, exposure=.9, openingPolicy="KEEP_LOTS_V1")
    with pytest.raises(ValueError, match="叠加"):
        personal_micro.CostRuntime.freeze({}, weights, {}, DAY, plan)


def test_expired_first_match_does_not_reuse_yesterdays_micro_filter():
    book, weights = book_for(100, .21)
    cross_live.freeze_weights(book, weights, DAY, OPEN.date(), OPEN.replace(day=14, hour=18))
    tomorrow = OPEN.replace(day=16)
    missed = cross_live.expire_weight_plan(book, "2026-12-15", tomorrow.date(), OPEN.replace(hour=18))
    assert missed and book["crossPlan"]["retryAttempt"]
    quote = SimpleNamespace(open=10., high=11., low=9., volume=100000)
    point = cross_live.match_weight_open(book, {CODE: quote}, tomorrow, tomorrow, 10000)
    assert point["events"][0]["quantity"] == 100 and "lotDecisions" not in point


def test_hold_needs_quotes_for_valuation_without_authorizing_a_rebalance():
    book, weights = book_for(100, .21)
    cross_live.freeze_weights(book, weights, DAY, OPEN.date(), OPEN.replace(day=14, hour=18), remaining={})
    assert not cross_live.quote_codes(book)
    book["costTrial"] = {"job": 1}
    assert cross_live.quote_codes(book) == {CODE} and not cross_live.requested_codes(book)
    quote = SimpleNamespace(open=10.2, high=11., low=9., volume=100000)
    point = cross_live.match_weight_open(book, {CODE: quote}, OPEN, OPEN, 10000)
    assert point["holdings"] == {CODE: 100} and point["equity"] == 10020
    assert not point["events"] and not point["stale"] and not point["unpricedTargets"]
    assert not point.get("lotDecisions")
