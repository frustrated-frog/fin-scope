from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import desk, quality_attribution, quality_followup, quality_study
from test_long_horizon_quality_study import prepare


def account(equity, cash, moves):
    return dict(capital=100, curve=[dict(day="2022-12-30", equity=100, receivable=0),
                                  dict(day="2023-01-03", equity=equity, receivable=cash)],
                contributions=[dict(A=.04, B=-.04), moves])


def test_shared_and_one_sided_contribution_differences_reconcile_to_the_cent():
    a = account(110.13, 1.5, dict(A=8.12, C=2.01))
    b = account(105.13, 2., dict(A=2.12, B=3.01))
    row = quality_attribution.reconcile(a, b)
    assert row["full"] == dict(net=.05, shared=.06, omitted=-.0301, added=.0201)
    assert row["annual"]["2022"]["net"] == 0
    assert row["annual"]["2023"] == row["full"]
    assert row["distribution"] == -.005
    assert row["negative"][0]["code"] == "B" and row["positive"][0]["pnl"] == 6
    with pytest.raises(ValueError, match="本金"):
        quality_attribution.reconcile(dict(a, capital=101), b)
    bad = deepcopy(b)
    bad["curve"][0]["day"] = "2023-01-04"
    with pytest.raises(ValueError, match="日期"):
        quality_attribution.reconcile(a, bad)
    a["contributions"][1]["A"] += .01
    with pytest.raises(ValueError, match="权益差"):
        quality_attribution.reconcile(a, b)


def test_desk_isolates_damaged_supplement_and_preserves_primary(tmp_path, monkeypatch):
    _, _, tape = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(quality_study.cash_notices, "corrected", lambda t, *args: t)
    base = quality_study.results.read

    def primary(*args, **kwargs):
        data = base(*args, **kwargs)
        data["study"]["coverage"] = dict(inputDigest=quality_followup.sealed.digest(tape.sources))
        return data

    monkeypatch.setattr(quality_study.results, "read", primary)
    quality_study.run(tmp_path)
    revised = quality_study.run(tmp_path, revised=True)
    extra = quality_followup.run(tmp_path)
    monkeypatch.setattr(quality_attribution, "attach_names", lambda *_: None)
    archive = quality_attribution.run(tmp_path)
    assert archive["followup"] == extra["digest"]
    assert len(archive["rows"]) == 8
    path = tmp_path / "paper.db"
    assert desk.report(path)["qualityGrowth"]["attribution"] == archive
    quality_attribution.location(tmp_path).write_text("{}")
    visible = desk.report(path)["qualityGrowth"]
    assert "diagnosticError" in visible and "attribution" not in visible
    assert visible["followup"]["digest"] == extra["digest"]
    (quality_followup.folder(tmp_path) / "report.json").write_text("{}")
    remaining = desk.report(path)["qualityGrowth"]
    assert remaining["digest"] == revised["digest"] and "followup" not in remaining
