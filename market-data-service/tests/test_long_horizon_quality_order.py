from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import quality_followup, quality_order, quality_scores, quality_study, signals
from test_long_horizon_quality_study import prepare


def test_rank_locks_preserve_unscored_ordinals_even_in_ties_and_at_the_boundaries():
    codes = np.array(["000005", "000002", "000004", "000001", "000003"])
    original = np.array([.1, .4, .4, .2, .1])
    candidate = np.arange(5.)
    valid = np.array([True, False, True, False, True])
    old = quality_order.order(codes, original)
    locked = quality_order.preserve(codes, original, candidate, valid)
    result = quality_order.order(codes, locked)
    assert codes[result].tolist() == ["000002", "000003", "000001", "000004", "000005"]
    assert result[~valid[old]].tolist() == old[~valid[old]].tolist()
    for allowed, expected in ((False, original), (True, candidate)):
        scores = quality_order.preserve(codes, original, candidate, np.full(5, allowed))
        assert quality_order.order(codes, scores).tolist() == quality_order.order(codes, expected).tolist()


def test_cash_rule_only_rejects_covered_profitable_firms_without_positive_operating_cash():
    codes = np.array([str(600000 + i) for i in range(6)])
    frame = signals.Sample(codes, np.ones(6), np.zeros((60, 6)), np.zeros((21, 6)), np.ones(6))
    actual = np.array([[0] * 6, [0] * 6, [1, -1, 1, 1, 1, 0], [-1, -2, 0, 1, -1, 0]])
    available = np.array([True, True, True, True, False, True])
    screened, keep = quality_order.select_pool(frame, actual, available)
    assert keep.tolist() == [False, True, False, True, True, True]
    assert screened.returns.shape == (60, 4) and screened.amounts.shape == (21, 4)
    row = quality_scores.Section(frame, {}, {"CASH_VETO": np.ones(4)}, frozenset(), {}, {"CASH_VETO": screened})
    assert row.choose("CASH_VETO", {"600000", "600002"}) == ["600001", "600003", "600004", "600005"]


def test_full_followup_stays_bound_to_both_versions_and_replays_all_paths(tmp_path, monkeypatch):
    baseline, dates, tape = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(quality_study.cash_notices, "corrected", lambda t, *args: t)
    base_read = quality_study.results.read

    def primary(*args, **kwargs):
        record = base_read(*args, **kwargs)
        record["study"]["coverage"] = dict(inputDigest=quality_followup.sealed.digest(tape.sources))
        return record

    monkeypatch.setattr(quality_study.results, "read", primary)
    with pytest.raises(ValueError, match="初算"):
        quality_followup.run(tmp_path)
    quality_study.run(tmp_path)
    with pytest.raises(ValueError, match="特别分红"):
        quality_followup.run(tmp_path)
    parent = quality_study.run(tmp_path, revised=True)
    new = quality_followup.run(tmp_path)
    assert new["parent"] == parent["digest"] and new["checks"]["accounts"] == 45
    assert len(new["comparison"]["tests"]) == 6
    assert quality_followup.run(tmp_path, check_only=True) == new
    for row in new["signals"]:
        assert row["raw"]["LOCK"] == row["raw"]["EP_ONLY"] == row["raw"]["LOCK_NO_CASH"]
    damaged = deepcopy(new)
    damaged["selections"]["LOCK"]["missing"] += 1
    with pytest.raises(ValueError, match="不平"):
        quality_followup.validate(tmp_path, damaged, parent, baseline, dates)
    with pytest.raises(ValueError, match="不符"):
        quality_followup.read(tmp_path, dict(parent, digest="another"), baseline, dates)
    assert new["launches"][-1]["days"] == baseline["launches"][-1]["days"]
