from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import payment_study as study
from test_long_horizon_payments import EX, PAY, carry


def test_original_holding_path_and_dividend_totals_must_match_until_first_payment():
    _, _, original = carry(None)
    _, payments, changed = carry(PAY)
    assert study.compare(changed, original, payments) == dict(settled=8, confirmed=1, credits=1,
                                                              newEvents=0, changed=0)
    original["curve"][0]["equity"] += .01
    with pytest.raises(ValueError, match="首次到账前"):
        study.compare(changed, original, payments)
    original["curve"][0]["equity"] -= .01
    changed["curve"][-1]["cash"] += .01
    with pytest.raises(ValueError, match="首次到账改变"):
        study.compare(changed, original, payments)


def test_new_or_unmatched_events_stay_in_receivables():
    _, _, original = carry(None)
    missing = SimpleNamespace(paydays={}, events=set())
    result = study.compare(original, original, missing)
    assert result["newEvents"] == 1 and result["settled"] == 0
    _, _, changed = carry(EX)
    with pytest.raises(ValueError, match="期末应收"):
        study.compare(changed, original, missing)


def test_wrong_source_digest_cannot_invoke_the_simulator(tmp_path, monkeypatch):
    monkeypatch.setattr(study.inputs, "read", lambda root: ([], dict(digest="wrong")))
    monkeypatch.setattr(study.original, "simulate", lambda *a, **k: pytest.fail("unexpected simulation"))
    with pytest.raises(ValueError, match="二次来源"):
        study.run(tmp_path)


def test_report_counts_confirmations_and_checks_independent_totals(monkeypatch):
    from finscope_market_data.long_horizon import payment_report as report
    evidence = [[EX, str(i), "confirmed", PAY] for i in range(509)] + [[EX, "other", "missing", None]]
    assert report.coverage(evidence, {EX, PAY})["later"] == 509
    raw = dict(evidence=evidence, dates=["2023-08-28", EX, PAY], checks=dict(settledCents=80, payments=1))

    def summary(*args):
        metric = dict(reset=0, credits=2, confirmed=1, settled=.8, newEvents=1, capital=1000, equity=1010,
                      net=.01, changed=2)
        return dict(metrics={"group": {"base": metric}})

    monkeypatch.setattr(study.continuous_report, "summarize", summary)
    result = report.summarize(None, raw)
    assert result["payments"]["confirmed"] == 509 and "reset" not in result["metrics"]["group"]["base"]
    raw["checks"]["settledCents"] = 79
    with pytest.raises(ValueError, match="合计"):
        report.summarize(None, raw)
    for event in ([EX, "1", "confirmed", PAY], [EX, "bad", "confirmed", None], [PAY, "bad", "confirmed", EX],
                  [EX, "bad", "missing", PAY], [EX, "bad", "confirmed", "2023-09-01"]):
        with pytest.raises(ValueError):
            report.coverage(evidence + [event], {EX, PAY})
