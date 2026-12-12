from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_targets
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_daily_execution import match_targets
from finscope_market_data.paper.cross_position import StagedProfit, tilt_entries
from finscope_market_data.paper.cross_rotation import RankHistory
from finscope_market_data.paper.cross_timing import execution_outcomes
from finscope_market_data.paper.cross_variants import Rule, Variant
from finscope_market_data.paper.engine import SHANGHAI, new_book

A, B, C = "600001", "600002", "600003"
DAYS = ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]


def holding(quantity=400):
    book = new_book(10000)
    book.update(cash=10000 - 10 * quantity, positions={
        A: dict(price=10., cost=10 * quantity, lots=[["2026-11-05", quantity]])
    })
    return book


def policy():
    return dict(method="EQUAL", maxWeight=1.)


def quotes(**prices):
    return {code: SimpleNamespace(close=value) for code, value in prices.items()}


def test_rank_history_tracks_same_two_names_only_and_resets_on_gaps_or_invalid_quotes():
    history = RankHistory()
    plan = RankedTargets(ranked=[C, B, A], exposure=.9, slots=1)
    rows = {A: {}, B: {}, C: {}}
    raw = quotes(**{A: 10, B: 10, C: 10})
    history.record(DAYS[0], plan, rows, raw)
    assert history.confirm(B, A, True) == 1
    history.record(DAYS[1], plan, rows, raw)
    assert history.confirm(C, A, True) == 1
    history.record(DAYS[2], plan, rows, raw)
    assert history.confirm(B, A, True) == 1
    assert history.lead(B, A) == 3
    history.record(DAYS[3], plan, rows, quotes(**{A: 10, B: float("nan"), C: 10}))
    assert history.lead(B, A) == 0 and history.lead(C, A) == 3
    history.record("2026-12-09", plan, rows, raw)
    assert history.lead(C, A) == 1
    history.record("2026-12-10", None, rows, raw)
    assert history.lead(C, A) == 0


@pytest.mark.parametrize("rule,prior,benchmark,expected", [
    (Rule.PERSIST, .01, .02, "ROTATE"), (Rule.DECAY_ROTATE, .01, .02, "KEEP"),
    (Rule.DECAY_ROTATE, -.01, -.02, "KEEP"), (Rule.DECAY_ROTATE, -.03, -.02, "ROTATE"),
    (Rule.DECAY_ROTATE, -.03, None, "KEEP"), (Rule.QUALIFIED, -.01, .02, "KEEP"),
])
def test_rotation_distinguishes_persistent_rank_from_persistent_eligibility(rule, prior, benchmark, expected):
    plan = RankedTargets(ranked=[B, A], exposure=.4, slots=1, rankBuffer=1, minimumHold=5)
    trial = Variant(None, rule, None, {}, {d: SimpleNamespace(index5=benchmark) for d in DAYS})
    trial.plan = plan
    raw = quotes(**{A: 10, B: 10})
    for i, day in enumerate(DAYS):
        rows = {A: dict(momentum_5=prior), B: dict(momentum_5=-.02 if i == 1 else .04)}
        target, _ = trial.manage(day, {A: .4}, policy(), holding(), rows, raw)
        event, = trial.signals[day]
        assert event["lead"] == min(i + 1, 3)
        if i < 2:
            assert event["kind"] == "KEEP"
        if i == 2:
            assert event["kind"] == expected
            assert set(target) == ({B} if expected == "ROTATE" else {A})
        if rule == Rule.QUALIFIED:
            assert event["qualified"] == [1, 0, 1, 2, 3][i]
            assert (event["kind"] == "ROTATE") == (i == 4)


def test_tranche_sale_consumes_only_filled_shares_and_never_buys_back_on_retry():
    book, guard = holding(500), StagedProfit()
    weights = {A: .8}
    terms = policy()
    signals = [dict(code=A, kind="DEFER")]
    guard.apply(weights, terms, book, signals)
    book["crossAllocation"] = terms
    assert signals[0]["trimShares"] == 200
    bar = SimpleNamespace(open=9., reference=10., prior_volume=10000, name="甲")
    start = datetime(2026, 12, 2, 9, 35, tzinfo=SHANGHAI)
    rejected, _ = match_targets(book, weights, {A: bar}, start, None)
    assert rejected[0]["fillStatus"] == "UNFILLED" and guard.remaining == {A: 200}
    bar.open = 10.
    partial, retry = match_targets(book, weights, {A: bar}, start.replace(day=3), None)
    assert partial[0]["fillStatus"] == "PARTIAL" and guard.remaining == {A: 100}
    bar.prior_volume = 100000
    filled, _ = match_targets(book, weights, {A: bar}, start.replace(day=4), retry)
    assert filled[0]["quantity"] == 100 and guard.remaining == {A: 0}
    assert match_targets(book, weights, {A: bar}, start.replace(day=7), None)[0] == []
    assert cross_targets.allocations(book, {}, {A: 10.})[1] == {}
    assert cross_targets.allocations(book, {A: .1}, {A: 10.})[1][A] < 300


@pytest.mark.parametrize("rule,rearmed", [(Rule.STAGED, True), (Rule.NO_REFILL, False), (Rule.MANAGED, True)])
def test_single_lot_strong_stock_kept_until_weakness_and_only_new_high_can_rearm(rule, rearmed):
    panel = SimpleNamespace(prices={"SH:" + A: dict(zip(DAYS, [(10., p, "QFQ", 1) for p in (11., 10.6, 11., 11.1, 10.4)]))})
    trial = Variant(None, rule, panel, {}, {d: SimpleNamespace(index5=.01) for d in DAYS})
    rows = {A: dict(momentum_5=.07)}
    book = holding(100)
    for i, day in enumerate(DAYS):
        held = {A: dict(stale=False, price=panel.prices["SH:" + A][day][1], averageCost=10.)}
        exits = trial.exits(day, held, rows)
        assert bool(exits) == (i == 4)
        _, terms = trial.manage(day, {} if exits else {A: .4}, policy(), book, rows, {})
        if i == 1:
            assert trial.signals[day][0]["kind"] == "PROTECT"
        if i in (1, 2):
            assert terms["profitReductions"] == {A: 0}
        if i == 3:
            assert ("profitReductions" not in terms) == rearmed
    assert trial.signals[DAYS[-1]][0]["kind"] == "EXIT"
    trial.profit.apply({}, {}, new_book(10000), [])
    assert not trial.profit.remaining


def test_entry_tilt_respects_original_budget_lots_and_gap_cap():
    plan = RankedTargets(ranked=[A, B, C], exposure=.9, slots=3)
    weights = {A: .3, B: .3, C: .3}
    book = new_book(10000)
    events, terms = [], policy()
    raw = quotes(**{A: 5., B: 10., C: 5.})
    sized = tilt_entries(plan, weights, terms, book, raw, events)
    assert sized == pytest.approx({A: .35, B: .3, C: .25})
    assert weights == {A: .3, B: .3, C: .3}
    assert [e["estimated"] for e in events] == [700, 500]
    assert sum(sized.values()) == pytest.approx(sum(weights.values()))
    book["crossAllocation"] = terms
    _, requested = cross_targets.allocations(book, sized, {A: 20.5, B: 11., C: 8.})
    assert requested[A] * 20.5 <= .40 * book["equity"]
    execution_outcomes(DAYS, {DAYS[0]: events}, [dict(side="BUY", code=A, at=DAYS[1], quantity=100, fillStatus="PARTIAL")])
    assert [e["outcome"] for e in events] == ["PARTIAL", "NO_ORDER"]


@pytest.mark.parametrize("cap,price,current,reason", [
    (.30, 5., 5., "CAP"), (.4, 5., 30., "BUDGET"), (.4, 15., 5., "LOT")
])
def test_entry_tilt_abstains_if_budget_or_lot_prevents_it(cap, price, current, reason):
    plan = RankedTargets(ranked=[A, B, C], exposure=.9, maxWeight=cap, slots=3)
    weights = {A: .30, B: .30, C: .30}
    signals = []
    raw = quotes(**{A: price, B: 10., C: current})
    assert tilt_entries(plan, weights, policy(), new_book(10000), raw, signals) == weights
    assert signals[0]["reason"] == reason
    assert tilt_entries(plan, weights, policy(), holding(), {}, []) == weights


def test_combined_rule_protects_one_holding_without_freezing_other_seats():
    plan = RankedTargets(ranked=[C, A, B], exposure=.8, slots=2, rankBuffer=2)
    trial = Variant(None, Rule.MANAGED, None, {}, {d: SimpleNamespace(index5=.01) for d in DAYS})
    trial.plan = plan
    book = holding()
    book["positions"][B] = dict(price=10., cost=4000, lots=[["2026-11-05", 400]])
    book["cash"] = 2000.
    trial.profit.remaining[A] = 100
    rows = {A: dict(momentum_5=.08), B: dict(momentum_5=-.04), C: dict(momentum_5=.04)}
    raw = quotes(**{A: 10., B: 10., C: 10.})
    for day in DAYS[:3]:
        target, terms = trial.manage(day, {A: .4, B: .4}, policy(), book, rows, raw)
    assert set(target) == {A, C}
    assert terms["profitReductions"] is trial.profit.remaining
    assert trial.signals[day][0]["code"] == B
    assert cross_targets.allocations(dict(book, crossAllocation=terms), target, {A: 10., B: 10., C: 10.})[1][A] == 300


def test_parent_exclusion_cancels_staging_and_full_exit_does_not_seed_reentry():
    guard = StagedProfit()
    events = [dict(code=A, kind="DEFER")]
    guard.apply({}, {}, holding(), events)
    assert not events and not guard.remaining
    guard.apply({B: .4}, policy(), holding(), [dict(code=A, kind="DEFER")])
    assert not guard.remaining


def test_next_close_reports_actual_remaining_shares_with_entitlements_and_liquidation():
    book = holding(100)
    book["positions"][A]["lots"].append(["9999-12-31", 20])
    signals = [dict(kind="TRIM", code=A), dict(kind="PROTECT", code=B), dict(kind="EXIT", code=C)]
    StagedProfit.record_close(book, signals, DAYS[1])
    assert signals[0]["heldAfter"] == 120 and signals[0]["heldDay"] == DAYS[1]
    assert signals[1]["heldAfter"] == 0 and "heldAfter" not in signals[2]
