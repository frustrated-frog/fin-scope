from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_comparison, cross_focus as focus
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_cycle import CycleProgram, record_exposure
from finscope_market_data.paper.cross_targets import allocations
from finscope_market_data.paper.cross_timing import Regime, execution_outcomes
from finscope_market_data.paper.cross_variants import Rule, Variant

A, B, C = "600001", "600002", "600003"
DAYS = [f"2026-12-{i:02}" for i in (4, 7, 8, 9, 10, 11)]


def test_pe_uses_all_other_valid_sector_members_before_screening():
    peers = {str(i): dict(industry="银行", pe=i) for i in range(1, 9)}
    rows = {**peers, A: dict(industry="银行", pe=60), B: dict(industry="地产", pe=50),
            C: dict(industry="银行", pe=-1), "missing": dict(industry="银行", pe=float("nan"))}
    frame = {code: rows[code] for code in (A, B, C)}
    assert focus.valuations(rows, frame) == {A: dict(industry="银行", pe=60, medianPe=4.5, peers=8)}
    del rows["1"]
    assert not focus.valuations(rows, frame)


def test_only_opted_in_program_sees_current_peers_and_growth():
    histories = {DAYS[0]: {A: dict(growing=2, streak=1)}}
    prices = {DAYS[0]: {A: dict(pe=10)}, DAYS[1]: {A: dict(pe=20)}}
    runtime = SimpleNamespace(decide_cross_section=lambda *args, **kw: kw["portfolio"])
    with pytest.raises(ValueError, match="日频策略研究输入"):
        CycleProgram(runtime, None, "FAIR_GROWTH", histories)
    original = {}
    for mode in ("FAIR_GROWTH", "DURABLE"):
        runner = CycleProgram(runtime, None, mode, histories, prices=prices)
        result = runner.decide_cross_section({A: {}}, DAYS[0], capital=10000, control=False, portfolio=original)
        assert result["earningsHistory"] == histories[DAYS[0]]
        assert result.get("peerValuation") == (prices[DAYS[0]] if mode == "FAIR_GROWTH" else None)
        assert not original


def test_development_reference_separates_filled_top_ups_and_valid_closes():
    dev = dict(positions={"WINNER": {DAYS[0]: dict(count=0, largest=0.), DAYS[1]: None,
                                     DAYS[2]: dict(count=2, largest=.41)}})
    trial = dict(rule="WINNER", signals={DAYS[0]: [dict(kind="WINNER_WAIT", reason="不足一手")],
                                         DAYS[1]: [dict(kind="WINNER", shares=100)],
                                         DAYS[2]: [dict(kind="WINNER", outcome="SAMPLE_END")]})
    assert cross_comparison._focus_summary(dev, trial) == dict(
        valuedDays=2, meanStocks=1., peakStockWeight=.41, skippedTopUps={"不足一手": 1},
        proposedTopUps=2, filledTopUps=1)
    budget = dict(rule="BUFFER", signals={DAYS[0]: [dict(kind="BUDGET", base=.4, target=.3)],
                                          DAYS[1]: [dict(kind="BUDGET", base=.5, target=.5)]})
    assert cross_comparison._focus_summary(dev, budget) == {"reducedBudgetDays": 1}


def test_valuation_preserves_incumbents_missing_and_tail_and_breaks_growth_ties():
    plan = RankedTargets(ranked=["held", A, "missing", B, C, "tail"], slots=2, exposure=.8)
    parent = SimpleNamespace(decide_cross_section=lambda *a, **kw: plan)
    prices = {A: dict(pe=60., medianPe=20.), B: dict(pe=10., medianPe=20.), C: dict(pe=1., medianPe=20.)}
    prices["tail"] = dict(pe=.01, medianPe=20.)
    history = {c: dict(growing=2, streak=1) for c in prices}
    assert focus.value_scores(prices, {A: history[A]})[A]["score"] == 3.5
    assert set(focus.value_scores(prices, {A: history[A]})) == {A}
    for rule, slots in [(Rule.FAIR_GROWTH, 2), (Rule.TWO, 2), (Rule.FOUR, 4)]:
        runner = Variant(parent, rule, None, {}, histories={DAYS[0]: history}, valuations={DAYS[0]: prices})
        decision = runner.decide_cross_section({}, DAYS[0], capital=10000, control=False,
                                               portfolio={"positionDetails": {"held": {}}})
        assert decision.slots == slots
        if rule == Rule.FAIR_GROWTH:
            assert decision.ranked == ["held", C, "missing", B, A, "tail"]
            assert runner.promoted[C]["kind"] == "VALUE_PICK"
        else:
            assert decision.ranked == plan.ranked
        assert plan.ranked == ["held", A, "missing", B, C, "tail"] and plan.slots == 2


def book():
    positions = {c: dict(price=10., cost=2600., lots=[("2026-11-20", 300)]) for c in (A, B)}
    return dict(positions=positions, equity=10000., cash=4000.)


def test_rebound_carry_has_no_lookahead_and_resets_on_gaps_and_regime_change():
    market = {day: SimpleNamespace(regime=Regime.WEAK, rebound=i == 1) for i, day in enumerate(DAYS)}
    assert [focus.recovery_start(market, day, True) for day in DAYS] == [None, *([DAYS[1]] * 3), None, None]
    assert focus.recovery_start(market, DAYS[2], False) is None
    market[DAYS[2]].regime = Regime.MIXED
    assert focus.recovery_start(market, DAYS[3], True) is None
    del market[DAYS[2]]
    assert focus.recovery_start(market, DAYS[3], True) is None


def test_only_increases_are_scaled_and_cash_is_distinct_from_a_missing_valuation():
    day = DAYS[0]
    market = {day: SimpleNamespace(regime=Regime.WEAK, rebound=False)}
    events = []
    original = {A: .4, B: .2, C: .2}
    adjusted, scale = focus.marginal_budget(original, book(), market, day, events, carry=False)
    assert scale == .75 and adjusted == pytest.approx({A: .375, B: .2, C: .15})
    assert events[0]["additions"] == pytest.approx(.3)
    record_exposure(book(), events, DAYS[1])
    assert events[0]["nextExposure"] == .6
    stale = dict(book(), stale=[A])
    assert focus.marginal_budget(original, stale, market, day, events, carry=True) == (original, None)
    panel = SimpleNamespace(members={day: {"SH:" + A: {"name": "甲"}}})
    assert focus.concentration(panel, day, stale) is None
    assert focus.concentration(panel, day, dict(book(), positions={})) == dict(count=0, largest=0.)
    assert focus.concentration(panel, day, book()) == dict(count=2, largest=.3, name="甲", code=A)


def tilt(current, events, policy, *, move=.2):
    plan = RankedTargets(ranked=[A, B], slots=2, exposure=.6, minimumHold=3)
    raw = {c: SimpleNamespace(close=10.) for c in (A, B)}
    return focus.tilt_winner(plan, {A: .3, B: .3}, policy, current, {A: {"relative_momentum_20": move}},
                             raw, DAYS[1], SimpleNamespace(index20=.1), events)


def test_winner_transfer_respects_next_open_cap_and_joins_actual_fill():
    events, policy = [], dict(method="EQUAL", maxWeight=1.)
    weights = tilt(book(), events, policy)
    assert weights == pytest.approx({A: .4, B: .2})
    assert events[0]["kind"] == "WINNER" and events[0]["extra"] == 100
    assert policy["entryCap"] == (A, .45)
    _, quantities = allocations(dict(book(), crossAllocation=policy), weights, {A: 12., B: 10.})
    assert quantities[A] * 12 <= 10600 * .45
    execution_outcomes(DAYS, {DAYS[1]: events}, [dict(code=A, side="BUY", quantity=100, at=DAYS[2], fillStatus="FILLED")])
    assert events[0]["executionDay"] == DAYS[2] and events[0]["shares"] == 100


@pytest.mark.parametrize("condition", ["locked", "cap", "weak", "loss", "stale", "rounding"])
def test_winner_never_forces_a_transfer(condition):
    current, events = book(), []
    policy = dict(method="EQUAL", maxWeight={"cap": .3, "rounding": .32}.get(condition, 1.))
    if condition == "locked":
        current["positions"][B]["lots"] = [(DAYS[0], 300)]
    if condition == "loss":
        current["positions"][A]["cost"] = 3200.
    if condition == "stale":
        current["stale"] = [B]
    assert tilt(current, events, policy, move=.08 if condition == "weak" else .2) == {A: .3, B: .3}
    assert "entryCap" not in policy
    if condition in ("locked", "cap", "rounding"):
        assert events[0]["kind"] == "WINNER_WAIT" and events[0]["reason"]
    else:
        assert not events
