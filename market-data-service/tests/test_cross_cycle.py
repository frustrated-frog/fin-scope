from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_job
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_cycle import (
    CycleProgram, RepeatEntry, growth_history, prioritize, record_exposure, scale_budget,
)
from finscope_market_data.paper.cross_timing import Regime, execution_outcomes
from finscope_market_data.paper.cross_variants import Rule, Variant
from finscope_market_data.research_statements import StatementHistory

A, B, C = "600001", "600002", "600003"
DAYS = [f"2026-12-{i:02}" for i in (1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16)]
DATES = {day: i for i, day in enumerate(DAYS)}


@pytest.mark.parametrize("options", [
    dict(dailyCycle="UNKNOWN"), dict(dailyTiming=False), dict(researchOnly=False),
    dict(direction={"pool": "MARKET_MINUTE"}),
])
def test_cycle_inputs_require_daily_research_without_activation(options):
    request = dict(researchDate=DAYS[0], dailyCycle="DURABLE", dailyTiming=True, researchOnly=True,
                   dynamicUniverse=True, portfolioAware=True, direction={"pool": "MARKET_DAILY"})
    with pytest.raises(ValueError, match="日频持仓研究"):
        cross_job.run(None, 1, request | options, None, None)


def test_earnings_only_includes_the_current_snapshot_and_does_not_modify_portfolio():
    def decide(rows, day, *, capital, control, portfolio):
        return portfolio

    history = {DAYS[0]: {A: dict(growing=1, streak=0)}, DAYS[1]: {A: dict(growing=3, streak=3)}}
    runner = CycleProgram(SimpleNamespace(decide_cross_section=decide), None, "DURABLE", history)
    portfolio = {}
    result = runner.decide_cross_section({A: {}}, DAYS[0], capital=10000, control=False, portfolio=portfolio)
    assert result == {"earningsHistory": history[DAYS[0]]}
    assert not portfolio


def test_single_quarters_use_disclosures_at_close_ignore_negative_base_and_later_revision(tmp_path):
    history = StatementHistory(tmp_path, [], DAYS[-1])
    # Standalone profit in Q1..Q3 was 5, -1, 3 and is now 6, 1, 4.
    for year, totals in ((2025, [5, 4, 7]), (2026, [6, 7, 11])):
        for quarter, cumulative in zip(["03-31", "06-30", "09-30"], totals):
            history.versions[A][f"{year}-{quarter}"]["netProfit"] = [(DAYS[0] + "T15:00:00", cumulative)]
    latest = history.versions[A]["2026-09-30"]["netProfit"]
    latest.append((DAYS[0] + "T15:00:01", 9))
    assert growth_history(history, A, DAYS[0]) == dict(period="2026-09-30", growing=2, streak=1)
    assert growth_history(history, A, DAYS[1]) == dict(period="2026-09-30", growing=1, streak=0)
    del history.versions[A]["2025-06-30"]
    assert growth_history(history, A, DAYS[1]) is None
    assert growth_history(history, B, DAYS[1]) is None


def test_only_reorder_observed_new_head_preserve_held_missing_tail_and_forecasts():
    names = [A, B, "missing", C, "tie", "tail"]
    plan = RankedTargets(ranked=names, slots=2, exposure=.8, expectedReturns=dict.fromkeys(names, .02))
    history = {name: dict(growing=i, streak=i) for name, i in zip(names, [0, 3, None, 2, 2, 3]) if i is not None}
    result, moved = prioritize(plan, {B}, history)
    assert result.ranked == [C, B, "missing", "tie", A, "tail"]
    assert plan.ranked == names and result.expectedReturns == plan.expectedReturns
    assert list(moved) == [C, "tie"]
    assert (moved[C]["before"], moved[C]["after"]) == (4, 1)


def market(regime=Regime.WEAK, rebound=False):
    return SimpleNamespace(regime=regime, rebound=rebound, index20=.03, breadth=.4)


def test_repeat_only_after_flat_within_ten_sessions_resets_on_repurchase():
    repeat = RepeatEntry()
    repeat.settle(DAYS[0], {A: 200, B: 100}, DATES)
    repeat.settle(DAYS[1], {A: 100, B: 100}, DATES)
    assert not repeat.sold
    repeat.settle(DAYS[2], {}, DATES)
    assert repeat.sold == {A: DAYS[2], B: DAYS[2]}
    repeat.settle(DAYS[3], {A: 100}, DATES)
    repeat.settle(DAYS[4], {}, DATES)
    assert repeat.sold == {A: DAYS[4], B: DAYS[2]}
    repeat.settle(DAYS[11], {}, DATES)
    assert B in repeat.sold
    repeat.settle("2026-12-17", {}, DATES | {"2026-12-17": 12})
    assert repeat.sold == {A: DAYS[4]}


@pytest.mark.parametrize("closes,move,expected", [
    ([10, 9, 9.5], .04, "REENTER"), ([10, 10, 11], .04, "WAIT"), ([10, 9, 8], .04, "WAIT"),
    ([10, 9, 10], .02, "WAIT"), ([10, None, 10], .08, "WAIT"), ([10, 9, 10], None, "WAIT"),
])
def test_repeat_uses_adjusted_closes_until_decision_only(closes, move, expected):
    prices = dict(zip(DAYS, closes + [100]))
    panel = SimpleNamespace(index=prices, close=lambda d, _: prices[d])
    repeat = RepeatEntry()
    repeat.sold[A] = DAYS[0]
    event = repeat.check(panel, DAYS[2], A, {"relative_momentum_20": move}, market())
    assert event["kind"] == expected
    if expected == "REENTER":
        assert event["pullback"] == pytest.approx(-.1)
        assert event["today"] == pytest.approx(.5 / 9)
    del prices[DAYS[1]]
    assert repeat.check(panel, DAYS[2], A, {"relative_momentum_20": .08}, market())["kind"] == "WAIT"


@pytest.mark.parametrize("regime,rebound,scale", [
    (Regime.WEAK, True, .75), (Regime.WEAK, False, .5), (Regime.MIXED, False, .75),
    (Regime.STRONG, False, 1.), (Regime.UNKNOWN, False, 1.),
])
def test_scale_after_allocation_preserves_parent_cap_and_records_actual_close(regime, rebound, scale):
    events = []
    state = market(regime, rebound)
    weights = {A: .4, B: .2}
    assert scale_budget(weights, {A}, state, [], new_only=True) == {A: .4, B: .2 * scale}
    assert scale_budget(weights, {A}, state, events, new_only=False) == {A: .4 * scale, B: .2 * scale}
    assert weights == {A: .4, B: .2}
    assert events[0]["target"] == pytest.approx(.6 * scale)
    book = dict(equity=10000, cash=3000, dividendReceivable=200)
    record_exposure(dict(book, stale=[A]), events, DAYS[1])
    assert "nextExposure" not in events[0]
    record_exposure(book, events, DAYS[1])
    assert events[0]["nextExposure"] == .68 and events[0]["nextDay"] == DAYS[1]


def test_cycle_blocks_rebuy_before_sizing_without_refill_or_new_buy_for_a_veto():
    plan = RankedTargets(ranked=[A, B, C], slots=2, exposure=.8)
    parent = SimpleNamespace(decide_cross_section=lambda *a, **kw: plan)
    panel = SimpleNamespace(index=DATES, close=lambda d, _: 10.)
    history = {c: dict(growing=n, streak=n) for c, n in [(A, 1), (B, 3)]}
    day = DAYS[2]
    trial = Variant(parent, Rule.CYCLE, panel, {}, {day: market()}, histories={day: history})
    trial.repeat.sold[A] = DAYS[0]
    rows = {A: {"relative_momentum_20": .04}, B: {}, C: {}}
    assert trial.decide_cross_section(rows, day, capital=10000, control=False,
                                      portfolio={"positionDetails": {}}).ranked == [B, A, C]
    assert trial.manage(day, None, None, {}, rows, {}) == (None, None)
    weights, policy = trial.manage(day, {A: .4, B: .4}, {"maxWeight": .4}, {"positions": {}}, rows, {})
    assert weights == {B: .2} and policy == {"maxWeight": .4}
    execution_outcomes(DAYS, trial.signals, [dict(at=DAYS[3], side="BUY", code=B, quantity=100, fillStatus="FILLED")])
    wait, pick, budget = trial.signals[day]
    assert wait["kind"] == "WAIT" and "outcome" not in wait
    assert pick["code"] == B and pick["shares"] == 100
    assert budget["base"] == .4 and budget["target"] == .2
