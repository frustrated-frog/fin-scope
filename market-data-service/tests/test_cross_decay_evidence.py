from datetime import datetime
from statistics import fmean

import pytest

from finscope_market_data.paper import cross_decay_evidence as checks
from finscope_market_data.paper import cross_environment as env


def days(value, n, label=env.UNKNOWN):
    return [
        {"day": i, "rates": {"excess": value}, "market": {"trend": label, "rotation": env.UNKNOWN}}
        for i in range(n)
    ]


def test_market_mix_with_common_support_and_unmatched_contribution():
    a = days(0.01, 10, "上涨") + days(-0.02, 20, "下跌") + days(0.03, 10, "震荡")
    b = days(-0.01, 30, "上涨") + days(-0.01, 10, "下跌") + days(-0.07, 9, "震荡") + days(0.04, 1)
    report = checks.regime_change(a, b, "trend")
    assert (report["developmentDays"], report["holdoutDays"]) == (30, 40)
    assert report["frequency"] == pytest.approx((0.2 - 0.5) * (-0.015))
    assert report["within"] == pytest.approx(-0.02 * 0.425 + 0.01 * 0.35)
    assert report["unmatched"] == pytest.approx((-0.07 * 9 + 0.04) / 50 - 0.03 * 10 / 40)
    for group in report["groups"]:
        if group["label"] in ("上涨", "下跌"):
            assert group["frequency"] + group["within"] == pytest.approx(group["change"])
        else:
            assert group["reason"] and "frequency" not in group
    assert report["groups"][3]["development"]["mean"] is None
    reverse = checks.regime_change(b, a, "trend")
    for key in ("frequency", "within", "unmatched"):
        assert report[key] == pytest.approx(-reverse[key])
    other = checks.regime_change(a, b, "rotation")
    assert other["within"] is None and other["frequency"] is None
    assert other["unmatched"] == pytest.approx(sum(report[k] for k in ("frequency", "within", "unmatched")))


def test_environment_uses_only_prior_close_marks_later_capture_and_checks_index(monkeypatch, tmp_path):
    cutoff = datetime.fromisoformat("2026-11-06T12:00:00+08:00")
    signal, day = "2026-11-02", "2026-11-03"

    def load(root, d, at):
        assert d <= signal and root == tmp_path and at == cutoff
        if d == signal:
            return {
                "close": 100,
                "covered": 350,
                "universe": 400,
                "index20": 0.01,
                "breadth": 0.7,
                "capturedAt": "2026-11-05T12:00:00+08:00",
            }

    monkeypatch.setattr(env, "load", load)
    rows = [{"signal": signal, "day": day}]
    assert checks.environments(tmp_path, rows, {signal: (98, 100)}, cutoff) == 1
    assert rows[0]["market"]["trend"] == "震荡"
    assert rows[0]["market"]["rotation"] == env.UNKNOWN
    assert checks.environments(tmp_path, rows, {signal: (98, 101)}, cutoff) == 0
    assert rows[0]["market"]["trend"] == env.UNKNOWN


def entry(code, gross=100):
    return {"new": True, "code": code, "basis": 1000, "gross": gross}


def row(i, *stocks):
    return {"signal": str(i - 1), "day": str(i), "stocks": stocks, "overnight": 0.02, "session": 0.05}


def bar(opening, closing):
    return (opening, closing, "QFQ", 1000)


def test_new_entries_same_sample_equal_by_signal_day_and_no_crossing_into_next_phase():
    rows = [
        row(1, entry("600000"), entry("600001", 0), {"new": False}),
        row(2, entry("600001", 0)),
        row(3, entry("600002")),
    ]
    prices = {
        "SH:600000": {"0": bar(4, 5), "1": bar(5, 5.5), "2": bar(6, 6)},
        "SH:600001": {"0": bar(1, 1), "1": bar(2, 2), "2": bar(2, 2), "3": bar(2, 2)},
        "SH:600002": {"2": bar(10, 10), "3": bar(10, 11), "4": bar(100, 100)},
    }
    checks_found = checks.entries(rows, prices)
    assert (checks_found["total"], checks_found["paired"], checks_found["days"]) == (4, 3, 2)
    assert checks_found["mean"] == pytest.approx(
        {"overnight": 0.25 - 0.02, "session": 0.025 - 0.05, "nextOpen": 0.05 - (1.05 * 1.02 - 1)}
    )
    obs = rows[0]["stocks"][0]["observation"]
    assert obs["nextDay"] == "2" and obs["session"] == pytest.approx(0.05)
    assert "observation" not in rows[0]["stocks"][2]
    assert "区间结束" in rows[2]["stocks"][0]["observation"]["reason"]


@pytest.mark.parametrize(
    "bad", [None, (10, 11, "NONE", 1000), (10, 11, "QFQ", 0), bar(10, 10.9), bar(10, float("nan"))]
)
def test_mismatched_or_missing_adjusted_prices_leave_all_entry_horizons_unknown(bad):
    rows = [row(1, entry("600000")), row(2)]
    result = checks.entries(rows, {"SH:600000": {"0": bar(10, 10), "1": bad, "2": bar(12, 12)}})
    assert result["missing"] and not result["paired"]
    assert all(v is None for v in result["mean"].values())


def test_remove_contiguous_realized_blocks_without_restarting_the_account():
    a = [{"day": i, "rates": {"excess": 0.04 if 7 <= i <= 11 else -0.01}} for i in range(21)]
    b = [{"day": i, "rates": {"excess": -0.05 if 9 <= i <= 13 else -0.02}} for i in range(20)]
    result = checks.sensitivity(a, b)
    assert result["upper"]["development"] == {"start": 7, "end": 11, "mean": pytest.approx(-0.01)}
    assert result["upper"]["holdout"] == {"start": 9, "end": 13, "mean": pytest.approx(-0.02)}
    assert result["upper"]["delta"] == pytest.approx(-0.01)
    candidates = [
        fmean(x["rates"]["excess"] for x in b[:j] + b[j + 5 :])
        - fmean(x["rates"]["excess"] for x in a[:i] + a[i + 5 :])
        for i in range(17)
        for j in range(16)
    ]
    assert result["lower"]["delta"] == pytest.approx(min(candidates))
    assert "reason" in checks.sensitivity(a, b[:-1])


def trade_slice(code, stage, edge=1, *, new=False):
    return {"code": code, "stage": stage, "new": new, "basis": 1000, "edge": edge}


def holding_row(*stocks):
    return {
        "opening": 10000,
        "stocks": list(stocks),
        "rates": {k: sum(s["edge"] for s in stocks if s["stage"] == k) / 10000 for k in ("buy", "carry", "sell")},
    }


def test_position_age_survives_additions_and_partial_sales_but_restarts_after_exit():
    rows = [
        holding_row(trade_slice("A", "buy", new=True), trade_slice("B", "buy", new=True)),
        holding_row(trade_slice("A", "carry", -3), trade_slice("A", "buy"), trade_slice("B", "carry")),
        holding_row(trade_slice("A", "sell"), trade_slice("A", "carry"), trade_slice("B", "sell")),
        holding_row(trade_slice("A", "sell"), trade_slice("B", "buy", new=True)),
        holding_row(trade_slice("B", "carry")),
    ]
    details = checks.stage_details(rows)
    assert [[s["holdingDay"] for s in r["stocks"]] for r in rows] == [[1, 1], [2, 2, 2], [3, 3, 3], [4, 1], [2]]
    assert details["buy"]["band"]["新开仓"]["stockDays"] == 3
    assert details["buy"]["band"]["加仓"]["stockDays"] == 1
    assert details["carry"]["band"]["第 2 日"] == pytest.approx(
        {
            "stockDays": 3,
            "days": 2,
            "mean": -1 / 50000,
            "weight": 0.06,
            "perUnit": -1 / 3000,
        }
    )
    assert details["carry"]["code"]["A"]["mean"] == pytest.approx(-2 / 50000)
    assert details["sell"]["band"]["第 3 至 5 日"]["days"] == 2
    assert details["sell"]["code"]["B"]["days"] == 1


def test_long_holding_boundaries_include_every_day_exactly_once_and_reject_unexplained_lots():
    rows = [holding_row(trade_slice("A", "buy", new=True))] + [
        holding_row(trade_slice("A", "carry")) for _ in range(11)
    ]
    values = checks.stage_details(rows)["carry"]["band"]
    assert {label: v["days"] for label, v in values.items()} == {
        "第 2 日": 1,
        "第 3 至 5 日": 3,
        "第 6 至 10 日": 5,
        "第 11 日起": 2,
    }
    with pytest.raises(ValueError, match="开仓"):
        checks.stage_details(rows[1:])
    rows[-1]["rates"]["carry"] = 0.5
    with pytest.raises(ValueError, match="分项"):
        checks.stage_details(rows)
