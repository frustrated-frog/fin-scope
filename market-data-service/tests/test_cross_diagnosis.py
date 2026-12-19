from copy import deepcopy

import pytest

from finscope_market_data.paper import cross_diagnosis as diagnosis
from finscope_market_data.paper import cross_hypothesis


def interval():
    return {
        "base": "2026-10-01",
        "end": "2026-11-01",
        "mean": dict.fromkeys(diagnosis.decay.STAGES, 0.001),
        "stages": {stage: {"days": 10, "perUnit": 0.002} for stage in diagnosis.decay.STAGES},
    }


def test_largest_unit_decline_with_simultaneous_drag_even_when_overall_excess_rises():
    left, right = interval(), interval()
    right["stages"]["buy"]["perUnit"] = -0.03
    right["stages"]["sell"]["perUnit"] = -0.01
    right["stages"]["carry"]["perUnit"] = -0.002
    delta = {"buy": 0, "sell": -0.001, "carry": -0.002, "excess": 0.01}
    lead = diagnosis.select(left, right, {"reason": None, "delta": delta})
    assert lead["stage"] == "sell" and lead["excessChange"] > 0
    assert "跳空" in lead["hypothesis"]
    assert lead["unitChange"] == pytest.approx(-0.012)
    assert lead["counterexample"] and lead["change"] and lead["falsifier"]


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("condition", ["sparse", "no unit", "position only", "noise", "blocked"])
def test_no_lead_if_participation_or_joint_decline_is_unproven(side, condition):
    left, right = interval(), interval()
    change = {"reason": None, "delta": {"buy": -0.01, "carry": 0, "sell": 0, "excess": -0.01}}
    right["stages"]["buy"]["perUnit"] = 0
    target = (left, right)[side]["stages"]["buy"]
    if condition == "sparse":
        target["days"] = 9
    elif condition == "no unit":
        target["perUnit"] = None
    elif condition == "position only":
        right["stages"]["buy"]["perUnit"] = 0.003
    elif condition == "noise":
        change["delta"]["buy"] = -1e-15
    else:
        change["reason"] = "样本不足"
    assert diagnosis.select(left, right, change) is None


def test_equal_declines_are_stable_and_only_selected_evidence_is_sealed():
    left, right = interval(), interval()
    right["stages"]["buy"]["perUnit"] = right["stages"]["carry"]["perUnit"] = -0.002
    delta = {"buy": -0.001, "carry": -0.001, "sell": 0, "excess": 0}
    lead = diagnosis.select(left, right, {"reason": None, "delta": delta})
    assert lead["stage"] == "buy"
    from types import SimpleNamespace

    item = SimpleNamespace(
        evidenceNumber=2, primaryMetric="NET", adaptation=lead["change"], counterexample=lead["counterexample"]
    )
    record = {"job": 1, "diagnosis": lead}
    observations = [{"job": 1, "detail": "另一项"}, deepcopy(record)]
    plan = cross_hypothesis.plan({"dynamicParent": {"job": 1}, "revisionTrigger": {}}, item, observations)
    assert plan["basis"] == record
