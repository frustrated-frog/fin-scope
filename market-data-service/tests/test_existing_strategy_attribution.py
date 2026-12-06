from types import SimpleNamespace

from finscope_market_data.paper.quality_attribution import roe_history
from finscope_market_data.paper.quality_roe_study import ARMS, HoldingsAudit, targets
from finscope_market_data.paper.reversal_exit_study import early_exit


def test_reversal_rule_exits_failed_recovery_only_on_next_session():
    friday, monday, tuesday = days = ["2026-12-04", "2026-12-07", "2026-12-08"]
    held = {"lots": [[friday, 100]]}
    minutes = {"600001": {friday: [("09:35", 10, 10, 10, 10, 1000), ("10:00", 10, 10, 9, 9, 1000)]},
               "600002": {friday: [("09:35", 10, 10, 10, 10, 1000), ("10:00", 10, 11, 10, 11, 1000)]}}
    sessions = SimpleNamespace(days=lambda code: minutes.get(code, {}))
    decide, observed = early_exit(days, sessions, None, cut_failed=True, extend_repaired=True)
    assert not decide(friday, "600001", held)
    assert decide(monday, "600001", held)
    assert not decide(monday, "600002", held)
    assert not decide(tuesday, "600002", held)
    assert not decide(monday, "600003", held)
    assert decide(tuesday, "600003", held)
    assert observed["600003", friday] is None


def test_roe_persistence_ignores_prior_period_revisions_published_later():
    original = dict(code="600001", period="2025-09-30", effective="2025-10-25T12:00:00", roe=.02)
    current = dict(code="600001", period="2026-09-30", effective="2026-10-25T12:00:00", roe=.03)
    revised = dict(original, effective="2026-12-02T12:00:00", roe=-.04)
    history = SimpleNamespace(versions=[original, current, revised], report=lambda code, cutoff: current)
    classify = roe_history(history)
    assert classify("600001", "2026-12-01") == "两期 ROE 均为正"
    assert classify("600001", "2026-12-02") == "当期 ROE 转正"


def test_roe_matched_arms_share_sector_size_weight_and_leave_unmatched_cash():
    market = {"A": {"industry": "甲", "cap": 10}, "B": {"industry": "乙", "cap": 20},
              "C": {"industry": "甲", "cap": 10}, "D": {"industry": "甲", "cap": 20}}
    orders = dict(zip(ARMS, (["A", "B", "C", "D"], ["C", "D"], ["D", "C", "A", "B"], ["C"])))
    raw, matched = targets(market, orders)
    assert raw[ARMS[0]].keys() == market.keys()
    for label in ARMS:
        assert list(matched[label]) == (["A"] if label == ARMS[0] else ["C"])
        assert sum(matched[label].values()) < 1
        assert sum(matched[label].values()) == raw[ARMS[0]]["A"]


def test_roe_holding_audit_records_actual_sector_and_cash_after_execution():
    day = "2026-12-07"
    audit = HoldingsAudit({day: {"A": ("甲", True), "B": ("乙", False)}})
    close = {"equity": 1000, "stale": []}
    for i, code, price in ((0, "A", 8), (1, "B", 6)):
        audit.record(i, day, {"crossPlan": {"day": day}, "crossTargets": {code: .9},
                              "positions": {code: {"price": price, "lots": [[day, 100]]}}}, close, [])
    result = audit.summary()
    assert result["stockExposure"] == .8
    assert result["controlExposure"] == .6
    assert round(result["targetDrift"], 6) == .1
    assert round(result["peerDrift"], 6) == .8
