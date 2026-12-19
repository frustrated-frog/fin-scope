from copy import deepcopy
from math import fsum
from statistics import fmean

import pytest

from finscope_market_data.paper import cross_decay as decay

CODE = "600000"
DAYS = [f"2026-11-0{i}" for i in range(2, 7)]


def fill(day, side, n, opening, price, fee):
    return {
        "code": CODE,
        "side": side,
        "action": "成交",
        "at": f"{day}T09:30:00+08:00",
        "quantity": n,
        "executionOpen": opening,
        "price": price,
        "fee": fee,
    }


def point(n=0, value=0, income=0):
    return {
        "holdings": {CODE: n} if n else {},
        "positionValues": {CODE: value} if n else {},
        "earnedCash": {CODE: income} if income else {},
    }


def portfolio():
    events = [
        [fill(DAYS[1], "BUY", 200, 10, 10.01, 5), {"action": "未成交"}],
        [fill(DAYS[2], "SELL", 100, 12, 11.99, 6)],
        [fill(DAYS[3], "BUY", 100, 10, 10.01, 5)],
        [fill(DAYS[4], "SELL", 200, 10, 9.99, 6)],
    ]
    marks = dict(
        zip(DAYS, [point(), point(200, 2200), point(100, 1100, 30), point(200, 2040), point()], strict=True)
    )
    bars = dict(
        zip(
            DAYS,
            [(v, c, "NONE", 1) for v, c in [(100, 100), (102, 105), (106, 103), (100, 100), (95, 97)]],
            strict=True,
        )
    )
    nav = [1, 1.0193, 1.0316, 1.025, 1.0202]
    window = DAYS, (nav, [1, 0.90, 0.99, 1, 1]), (events, []), [10000, 10000], [1, 1.05, 1.03, 1, 0.97]
    return window, marks, bars


def test_opening_clock_cash_and_dividend_belong_to_the_correct_shares():
    data = portfolio()
    before = deepcopy(data)
    rows = decay.daily(*data)
    assert data == before
    buy, sale, add, exit_day = rows
    intraday = 105 / 102 - 1
    assert buy["parts"] == pytest.approx(
        {
            "cash": -500,
            "timing": 2000 * intraday,
            "buy": 200 - 2000 * intraday,
            "sell": 0,
            "carry": 0,
            "fees": -5,
            "slippage": -2,
        }
    )
    assert buy["stocks"][0]["new"]
    assert (buy["missed"], buy["fills"]) == (1, 1)
    assert buy["rates"]["excess"] == pytest.approx(0.0193 - 0.05)
    assert sale["rates"]["gap"] == pytest.approx(123 / 10193 - 0.10)
    assert sale["parts"] == pytest.approx(
        {
            "cash": -7993 * (103 / 105 - 1),
            "timing": 1100 * 3 / 105,
            "buy": 0,
            "sell": 115 - 1100 / 105,
            "carry": 15 + 2200 / 105,
            "fees": -6,
            "slippage": -1,
        }
    )
    assert [s["income"] for s in sale["stocks"]] == [15, 15]
    assert [(s["stage"], s["shares"], s["basis"], s["gross"], s["new"]) for s in add["stocks"]] == [
        ("buy", 100, 1000, 20, False),
        ("carry", 100, 1100, -80, False),
    ]
    assert exit_day["parts"]["sell"] == pytest.approx(-40 + 2040 * 0.05)
    assert exit_day["stocks"][0]["reference"] == pytest.approx(-0.05)
    assert exit_day["parts"]["timing"] == pytest.approx(-2040 * 0.02)
    for row in rows:
        assert fsum(row["parts"].values()) == pytest.approx(row["excess"])
        assert row["net"] == pytest.approx(fsum(s["gross"] - s["fees"] + s["slippage"] for s in row["stocks"]))
    summary = decay.summarize(rows)
    assert (summary["fees"], summary["slippage"], summary["pnl"]) == (22, -6, 202)
    assert summary["mean"]["excess"] == pytest.approx(fmean(row["excess"] / row["opening"] for row in rows))
    assert summary["net"] == pytest.approx(0.0202)
    assert summary["drawdown"] == pytest.approx(1 - 10202 / 10316)
    assert summary["stages"]["buy"]["weight"] == pytest.approx((0.20 + 1000 / 10316) / 4)
    for stage, stats in summary["stages"].items():
        assert stats["weight"] * stats["perUnit"] == pytest.approx(summary["mean"][stage])


def test_same_open_multiple_fills_keep_per_order_rounding_and_signed_price_improvement():
    orders = [fill(DAYS[1], "BUY", 100, 10.00005, 9.99, 5) for _ in range(2)]
    row = decay.explain(point(), point(200, 2000), orders, 100, (100, 100), 10000, 9992)
    assert row["parts"]["slippage"] == 2.02
    assert row["fills"] == 2 and len(row["stocks"]) == 1
    assert row["stocks"][0]["gross"] == -0.02


@pytest.mark.parametrize(
    "bad,reason",
    [
        (lambda w, m, p: p.pop(DAYS[1]), "开盘或收盘"),
        (lambda w, m, p: p.update({DAYS[1]: (None, 105, "NONE", 1)}), "开盘或收盘"),
        (lambda w, m, p: w[4].__setitem__(2, 1.02), "基准不符"),
        (lambda w, m, p: w[1][1].__setitem__(2, 0), "净值"),
        (lambda w, m, p: w[2][0][0][0].pop("executionOpen"), "开盘参考价"),
        (lambda w, m, p: w[2][0][0][0].update(at=DAYS[1] + "T10:15"), "开盘窗口"),
        (lambda w, m, p: w[2][0][1][0].update(quantity=300), "股数"),
        (lambda w, m, p: m[DAYS[2]]["earnedCash"].update({CODE: 29.99}), "权益变动不符"),
        (lambda w, m, p: w[2][0][0].append(fill(DAYS[1], "BUY", 100, 10.01, 10.02, 5)), "开盘参考价不一致"),
    ],
)
def test_refuse_a_broken_bridge(bad, reason):
    data = portfolio()
    bad(*data)
    with pytest.raises(ValueError, match=reason):
        decay.daily(*data)


def test_compare_daily_means_split_exposure_and_unit_effects_and_withhold_low_samples():
    rows = decay.daily(*portfolio())
    a, b = decay.summarize(rows[:2] * 10), decay.summarize(rows[2:] * 10)
    report = decay.contrast(a, b)
    reverse = decay.contrast(b, a)
    assert report["reason"] is None
    weaker = report if report["delta"]["excess"] < 0 else reverse
    assert weaker["drag"] == min(decay.PARTS, key=weaker["delta"].get)
    assert report["drag"] is None or reverse["drag"] is None
    for stage, change in report["stages"].items():
        assert fsum(change.values()) == pytest.approx(report["delta"][stage])
        assert change["perUnit"] == pytest.approx(-reverse["stages"][stage]["perUnit"])
    assert decay.contrast(a, decay.summarize(rows))["drag"] is None
    assert "20" in decay.contrast(a, decay.summarize(rows))["reason"]
    assert "10" in decay.contrast(a, {**b, "active": 9})["reason"]


def test_idle_is_measured_but_never_counted_as_negative_stock_selection():
    window, _, bars = portfolio()
    idle = DAYS, ([1] * 5, [1] * 5), ([[]] * 4, []), [10000, 10000], window[-1]
    rows = decay.daily(idle, {d: point() for d in DAYS}, bars)
    summary = decay.summarize(rows)
    assert summary["active"] == 0
    assert summary["mean"]["cash"] == pytest.approx(-summary["mean"]["index"])
    assert summary["stages"]["carry"]["perUnit"] is None
    report = decay.contrast(decay.summarize(decay.daily(*portfolio())), summary)
    assert "空仓" in report["reason"] and report["drag"] is None
    assert "reason" in report["stages"]["buy"]
