from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import cash_notices, desk, market, quality_archive, quality_review, quality_study
from test_long_horizon_quality_study import prepare


def test_special_cash_is_separate_from_reference_adjustment_and_old_notices():
    days = ("2025-01-14", "2025-01-15", "2026-10-29", "2026-10-30")
    bars = np.zeros((4, 2), dtype=market._BAR)
    bars["close"][0, 0] = 8.80
    bars["previous"][1, 0] = 8.45
    bars["close"][2, 1] = 4.97
    bars["previous"][3, 1] = 4.90
    tape = market.Tape(days, ("000685", "000958"), bars, np.ones(4), np.ones(4), {}, {}, {})
    revised = cash_notices.corrected(tape, quality_review.NOTICES)
    assert revised.actions["2025-01-15", "000685"][0]["cash"] == .35
    assert revised.actions["2026-10-30", "000958"][0]["cash"] == .07
    assert quality_review.NOTICES[0].reference == .3482488
    assert tape.actions == {} and not set(quality_review.NOTICES).intersection(cash_notices.NOTICES)
    with pytest.raises(ValueError, match="叠加"):
        cash_notices.corrected(revised, quality_review.NOTICES)


def test_cash_review_is_a_separate_checked_ledger_and_does_not_replace_the_original(tmp_path, monkeypatch):
    baseline, dates, tape = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(cash_notices, "corrected", lambda original, *args: original)
    with pytest.raises(ValueError, match="已封存"):
        quality_study.run(tmp_path, revised=True)
    old = quality_study.run(tmp_path)
    assert quality_review.public(tmp_path, baseline, dates, old) == old
    with pytest.raises(ValueError, match="尚未封存"):
        quality_study.run(tmp_path, revised=True, check_only=True)
    updated = quality_study.run(tmp_path, revised=True)
    assert updated["digest"] != old["digest"] and updated["reviewOf"] == old["digest"]
    assert updated["cashReview"]["changed"] == 0 and len(updated["cashReview"]["notices"]) == 2
    assert quality_study.run(tmp_path, revised=True, check_only=True) == updated
    assert quality_archive.read(tmp_path, baseline, dates) == old
    assert desk.report(tmp_path / "paper.db")["qualityGrowth"] == updated
    with pytest.raises(ValueError, match="信号"):
        quality_review.comparison(old, dict(updated, signals=[]))
    damaged = deepcopy(baseline)
    damaged["launches"][0]["accounts"]["EP_ONLY"]["delay"]["net"] = .5
    with pytest.raises(ValueError, match="配对"):
        quality_review.check_control(tmp_path, damaged, tape)
    (quality_archive.folder(tmp_path, revised=True) / "report.json").write_text("{}")
    assert "qualityError" in desk.report(tmp_path / "paper.db")
    assert quality_archive.read(tmp_path, baseline, dates) == old
