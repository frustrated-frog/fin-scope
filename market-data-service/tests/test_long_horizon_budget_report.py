from copy import deepcopy
from pathlib import Path

import pytest

from finscope_market_data.long_horizon import budget_report as report, income_protocol as spec, risk_budget as model


def part():
    metric = dict(net=.08, drawdown=-.10)
    metrics = {k: {c: metric.copy() for c in ("base", "delay", "friction")} for k in model.RULES}
    for value in metrics[model.MAIN].values():
        value["net"] = .13
    metrics[model.ORIGINAL]["base"]["drawdown"] = -.15
    stress = {k: v["base"].copy() for k, v in metrics.items()}
    return dict(metrics=metrics, stress=stress, risk=dict(required=.05))


def test_drawdown_relative_to_original_overnight_under_each_valuation():
    data = part()
    assert all(report.controls(data).values())
    data["stress"][model.MAIN]["drawdown"] -= .00001
    assert report.controls(data) == dict(drawdown=True, stressDrawdown=False, beatsFixed=True, beatsRiskBase=True)
    data["metrics"][model.ORIGINAL]["base"]["drawdown"] = -.0699
    data["risk"]["required"] = -.03
    assert not report.controls(data)["drawdown"]
    data["metrics"][model.ORIGINAL]["base"]["drawdown"] = -.07
    data["metrics"]["RISK_BASE"]["base"]["net"] = .13
    data["metrics"]["FIXED"]["base"]["net"] = .135
    assert report.controls(data) == dict(drawdown=True, stressDrawdown=True, beatsFixed=False, beatsRiskBase=False)


def test_risk_exposure_requires_the_preregistered_span_and_all_seven_pairs():
    sample = [dict(day="2013-01-31", volatility=.12, scale=1.), dict(day="2013-02-28", volatility=.36, scale=.5)]
    assert report.exposure("past", sample) == dict(months=2, reduced=1, minimum=.5, average=.75,
                                                  day="2013-02-28", peak=.36, required=.05)
    for name, (_, _, fund, _) in spec.SPANS.items():
        assert report.pairs(name) == tuple((model.MAIN, k) for k in (*model.RULES[1:], "510300", fund))
    assert sum(len(report.pairs(name)) for name in spec.SPANS) == report.FAMILY == 21


def test_controls_cannot_substitute_for_failed_primary_or_hide_a_single_pending_case(monkeypatch):
    def summarize(folder, name, source, raw, rules, pairs):
        row = part()
        row.update(refs={"510300": 0., spec.SPANS[name][2]: .05}, pending={k: 0 for k in rules},
                   tests=[dict(left=a, right=b, mean=.01, p=.0001) for a, b in pairs])
        if name == "latest":
            row["pending"]["FIXED"] = 1
        return row

    monkeypatch.setattr(report.evidence, "summarize", summarize)
    original = {k: dict(signals=[dict(day="2013-01-31", volatility=.12, scale=1.)],
                        prefixes=[{}], trials=[dict(review=part()["stress"])]) for k in spec.SPANS}
    saved = deepcopy(original)
    result = report.report(Path("."), {"parts": dict.fromkeys(spec.SPANS)}, original)
    assert result["primary"] == model.MAIN and not result["passed"]
    assert all(result["parts"]["past"]["gates"].values())
    assert result["parts"]["middle"]["tests"][0]["adjusted"] == pytest.approx(.0021)
    assert not result["parts"]["latest"]["gates"]["reconciled"]
    assert original == saved
