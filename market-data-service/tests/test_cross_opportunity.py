from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_opportunity as opportunity
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_timing import execution_outcomes
from finscope_market_data.paper.cross_variants import Rule, Variant
from finscope_market_data.research_statements import StatementHistory

A, B, C = "600001", "600002", "600003"
DAY = "2026-12-11"
DAYS = ["2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", DAY]


def test_cash_change_uses_overlapping_reported_years_and_ignores_later_restatement(tmp_path):
    statements = StatementHistory(tmp_path, [], DAY)
    cutoff = DAY + "T15:00:00"
    periods = ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    for period, cash in zip(periods, [2, 3, 4, 1, 2, 6]):
        statements.versions[A][period] = dict(totalAssets=[(cutoff, 100.)], operatingCashFlow=[(cutoff, cash)])
    later = DAY + "T15:01:00"
    statements.versions[A][periods[-1]]["operatingCashFlow"].append((later, 10))
    assert opportunity.cash_change(statements, A, cutoff, "通信") == pytest.approx(.03)
    assert opportunity.cash_change(statements, A, later, "通信") == pytest.approx(.07)
    assert opportunity.cash_change(statements, A, cutoff, "银行") is None
    del statements.versions[A][periods[1]]
    assert opportunity.cash_change(statements, A, cutoff, "通信") is None


def test_industry_uses_unscreened_peers_excludes_self_and_requires_eight_joint_reports():
    rows = {str(i): dict(industry="通信", earnings_yoy=1 if i < 2 else -1, relative_momentum_20=-1)
            for i in range(8)}
    frame = {A: dict(industry="通信", earnings_yoy=1, relative_momentum_20=.1)}
    rows.update(frame)
    assert opportunity.peer_breadth(rows, frame)[A] == dict(peers=8, peerGrowth=.25, peerRise=0.)
    rows["0"]["earnings_yoy"] = None
    assert not opportunity.peer_breadth(rows, frame)


def test_flow_uses_exact_previous_five_sessions_and_never_fills_missing_days():
    bars = {d: [1, 1, "QFQ", 50, 100] for d in DAYS}
    panel = SimpleNamespace(prices={"SH:" + A: bars})
    flows = {(d, A): (prev, v) for d, prev, v in zip(DAYS[1:], DAYS, [10, 0, -5, 3, 2])}
    assert opportunity.sustained_flow(panel, DAY, A, flows) == dict(inflowDays=3, flowShare=.02)
    for invalid in [(DAYS[3], 999), (DAYS[4], 99), (DAYS[2], float("nan"))]:
        flows[DAYS[3], A] = invalid
        assert opportunity.sustained_flow(panel, DAY, A, flows) is None
    del flows[DAYS[3], A]
    assert opportunity.sustained_flow(panel, DAY, A, flows) is None


def test_incomplete_entries_do_not_move_in_joint_selection():
    frame = {A: dict(industry="未知")}
    panel = SimpleNamespace(prices={})
    snapshot = opportunity.quality_inputs(panel, DAY, frame, frame)
    scores, _ = opportunity.entry_metrics(panel, DAY, frame, {}, snapshot)
    assert scores == dict(GROWTH={}, INDUSTRY={}, INFLOW={}, BLEND={})
    assert opportunity.reorder([A, B, C], {}, {A: .1, C: .9}) == [C, B, A]
    assert opportunity.reorder([A, B, C], {A: {}}, {A: .1, C: .9}) == [A, B, C]


def simulate(rule, ranking, gain, move, *, recent=False, benchmark=.01, stale=False):
    plan = RankedTargets(ranked=ranking, slots=1, exposure=.9, minimumHold=5)
    parent = SimpleNamespace(decide_cross_section=lambda *args, **kwargs: plan)
    metrics = (dict(GROWTH={B: .1, C: .9}), {C: dict(earnings=.3, cashChange=.05)})
    trial = Variant(parent, rule, None, {}, {DAY: SimpleNamespace(index5=benchmark)}, {DAY: metrics})
    rows = {A: dict(momentum_5=move, relative_momentum_20=.1), B: {}, C: {}}
    raw = {c: SimpleNamespace(close=10.) for c in rows}
    lots = [(DAYS[0], 100), (DAYS[4] if recent else DAYS[0], 100)]
    book = dict(equity=10000, positions={A: dict(lots=lots, price=10., cost=2000 / (1 + gain))},
                stale=[A] if stale else [])
    assert trial.decide_cross_section(rows, DAY, capital=10000, control=False,
                                     portfolio={"positionDetails": {A: {}}}) == plan
    weights, _ = trial.manage(DAY, {ranking[0]: .9}, {}, book, rows, raw)
    return weights, trial.signals[DAY]


def test_extend_only_profitable_outperformers_still_allowed_by_parent():
    weights, events = simulate(Rule.EXTEND, [B, A], .02, .03)
    assert weights == {A: .9} and events[0]["kind"] == "EXTEND"
    assert simulate(Rule.EXTEND, [B], .02, .03) == ({B: .9}, [])
    assert simulate(Rule.EXTEND, [B, A], .02, .01) == ({B: .9}, [])
    assert simulate(Rule.EXTEND, [B, A], .02, .03, benchmark=None) == ({B: .9}, [])
    assert simulate(Rule.EXTEND, [B, A], -.01, .03) == ({B: .9}, [])
    assert simulate(Rule.EXTEND, [B, A], .02, .03, stale=True) == ({B: .9}, [])


def test_shorten_respects_all_lots_and_buy_and_sell_outcomes_do_not_cross():
    assert simulate(Rule.DURATION, [A, B], -.01, -.03, recent=True) == ({A: .9}, [])
    assert simulate(Rule.DURATION, [A, B], -.01, -.03, benchmark=-.04) == ({A: .9}, [])
    weights, sales = simulate(Rule.SHORTEN, [A, B], -.01, -.03)
    assert weights == {B: .9} and sales[0]["kind"] == "SHORTEN"
    weights, picks = simulate(Rule.GROWTH, [B, C], -.01, -.03)
    assert weights == {C: .9} and picks[0]["beforeRank"] == 2 and picks[0]["afterRank"] == 1
    tomorrow = (date.fromisoformat(DAY) + timedelta(days=3)).isoformat()
    orders = [dict(at=tomorrow, side=side, code=code, quantity=q, fillStatus=state)
              for code, side, q, state in [(A, "SELL", 0, "BLOCKED"), (C, "BUY", 100, "PARTIAL")]]
    execution_outcomes([DAY, tomorrow], {DAY: sales + picks}, orders)
    assert sales[0]["outcome"] == "BLOCKED" and picks[0]["shares"] == 100
