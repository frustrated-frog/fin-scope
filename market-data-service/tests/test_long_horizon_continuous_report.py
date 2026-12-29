import pytest

from finscope_market_data.long_horizon import continuous_report as report


def test_drawdown_uses_the_last_matching_high_and_first_recovery_or_none():
    dates = [f"2016-02-{day:02d}" for day in range(1, 8)]
    values = [100., 120., 120., 60., 119., 120., 125.]
    result = report.profile(dates, values)
    assert (result["high"], result["low"], result["recovery"]) == (dates[2], dates[3], dates[5])
    assert result["drawdown"] == -.5 and result["net"] == .25
    earlier = report.profile(dates[:5], values[:5])
    assert earlier["recovery"] is None
    assert report.profile(["2020-01-01", "2024-01-01"], [100., 146.41])["annualized"] == pytest.approx(.1, abs=.00001)
    with pytest.raises(ValueError, match="净值"):
        report.profile(dates, [float("nan")] * len(dates))


def test_worst_window_begins_after_the_anchor_and_excludes_the_partial_last_month():
    dates = [str(i) for i in range(15)]
    path = [100.] * 12 + [150., 80., .1]
    summary = report.holding(dates, path, [1.] * len(path), list(range(14)), 12)
    assert summary["count"] == 2 and summary["goals"] == summary["positive"] == 1
    assert (summary["start"], summary["end"]) == ("2", "13")
    assert summary["worst"] == pytest.approx(-.20)
    assert summary["median"] == pytest.approx(.15)
    with pytest.raises(ValueError, match="完整"):
        report.holding(dates, path, path, list(range(14)), 36)


def test_receivable_contributes_to_equity_but_not_to_the_alternate_valuation():
    dates = ["2022-12-30", "2023-12-29"]
    row = dict(equity=275000., cash=3000., receivable=5000., day=dates[1])
    book = dict(capital=250000, curve=[row])
    metric = dict(net=275000./250000-1, drawdown=0., pending=0)
    detail, nav = report.account(book, dates, metric, "base", .20)
    assert detail["withoutReceivable"] == pytest.approx(.08)
    assert detail["cash"] == 3000. and detail["reset"] == .2
    assert nav == [250000., 275000.]
    row["cash"] = -.01
    with pytest.raises(ValueError, match="现金"):
        report.account(book, dates, metric, "base", .20)


def test_missing_proof_or_malformed_timeline_does_not_publish(tmp_path):
    with pytest.raises(ValueError, match="缺少"):
        report.run(tmp_path)
    assert not report.study.folder(tmp_path).exists()
    with pytest.raises(ValueError, match="连续核验"):
        report.summarize(tmp_path, dict(dates=["2026-12-14", "2026-12-25"], refs={}))
