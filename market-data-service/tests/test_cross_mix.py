import json
from datetime import date, datetime
from statistics import correlation, fmean
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_live, research_rights
from finscope_market_data.paper import cross_mix as mix
from finscope_market_data.paper.engine import money, new_book

DAYS = ["2026-10-30"]
for _ in range(45):
    DAYS.append(str(next_session(date.fromisoformat(DAYS[-1]))))


def mark(code, value, cash=0):
    return {
        "holdings": {code: 100} if value else {},
        "positionValues": {code: value} if value else {},
        "cash": cash,
        "receivable": 0,
    }


def account(
    job,
    values,
    *,
    code=None,
    days=None,
    capital_outside=0,
    source="daily",
    index=None,
    phase="development",
    orders=None,
):
    days = days or DAYS[: len(values)]
    marks = {
        d: mark(code or str(600000 + job), v - capital_outside, capital_outside)
        for d, v in zip(days, values, strict=True)
    }
    return mix.series(
        {"job": job, "source": source, "phase": phase},
        days,
        values,
        marks,
        orders or [[] for _ in days[1:]],
        index or [1] * len(days),
    )


def test_actual_capital_and_joint_drawdowns_include_the_common_base():
    a = account(1, [10000, 9000, 9500, 10500, 9000])
    b = account(2, [20000, 18000, 17800, 20200, 19000])
    r = mix.compare(a, b)
    assert r["leftWeight"] == pytest.approx(1 / 3)
    assert r["combined"]["pnl"] == -2000 and r["combined"]["net"] == pytest.approx(-2 / 30)
    assert r["combined"]["peak"] == DAYS[0] and r["combined"]["trough"] == DAYS[1]
    assert r["combined"]["recovered"] == DAYS[3]
    assert r["combined"]["drawdown"] == pytest.approx(0.1)
    assert r["reduction"] == pytest.approx(0.01)
    risk = r["risk"]
    assert risk["underwater"] == 3 and risk["longest"] == 2 and risk["bothDown"] == 2
    assert risk["jointDepth"] == pytest.approx(0.1) and risk["deepest"] == DAYS[1]
    assert risk["sharedDays"] == 0 and risk["invested"] == 4 and risk["meanOverlap"] == 0
    assert r["dependence"]["rho"] is None and "20" in r["dependence"]["reason"]
    assert r["rows"][-1]["combined"]["change"] == pytest.approx(28000 / 30700 - 1)
    assert mix.compare(b, a)["combined"] == r["combined"]


@pytest.mark.parametrize("personal", [True, False])
def test_forward_close_earns_dividend_after_open_sale_only_once(tmp_path, monkeypatch, personal):
    prior, sale, payment = DAYS[:3]
    code = "600001"
    book = new_book(10000)
    book.update(cash=9995, crossTargets={})
    if personal:
        book["personalProfile"] = {"name": "personal"}
    claim = {"code": code, "shares": 100, "day": sale}
    research_rights.merge(
        claim, [{"ex_date": sale, "pay_date": payment, "dividend_per_share": 0.2, "per_share_bonus": 0}]
    )
    book["entitlements"] = {sale + "/" + code: claim}
    spec = {"rule": {"crossCadence": "DAILY", "crossPortfolioAware": True}, "capital": 10000}
    lab = SimpleNamespace(
        path=tmp_path / "paper.db", index_store=SimpleNamespace(daily_history_as_of=lambda *_: [])
    )
    closes = {}

    def capture(paper, row, settled, status, point):
        closes[point["at"][:10]] = point
        row["book"] = json.dumps(settled)

    monkeypatch.setattr(cross_live, "next_session", lambda *_: None)
    monkeypatch.setattr(cross_live.alpha_forward_prices, "equity_session", lambda *_: ({}, None))
    monkeypatch.setattr(cross_live, "write", capture)
    row = {"id": 1, "book": json.dumps(book), "spec": json.dumps(spec), "started": prior}
    for day in [sale, payment]:
        cross_live.evening(lab, [row], datetime.fromisoformat(day + "T18:00:00+08:00"))
    assert closes[sale]["receivable"] == 20 and closes[payment]["receivable"] == 0
    assert closes[payment]["cash"] == 10015 and "earnedCash" not in closes[payment]
    if personal:
        assert "earnedCash" not in closes[sale]
        return
    assert closes[sale]["earnedCash"] == {code: 20}
    closes[prior] = mark(code, 1000, 9000)
    fill = {"action": "成交", "code": code, "side": "SELL", "price": 10, "fee": 5, "quantity": 100}
    series = mix.series(
        {"job": 1, "source": "forward", "phase": "forward"},
        [prior, sale, payment],
        [10000, 10015, 10015],
        closes,
        [[fill], []],
        [1, 1, 1],
    )
    assert series.closes[sale]["traded"] == -5 and series.closes[sale]["other"] == 20
    assert series.closes[payment]["other"] == 0


def test_align_interval_endpoints_keep_existing_stock_and_omit_pre_window_fills():
    buy = {"code": "600001", "side": "BUY", "action": "成交", "quantity": 100, "price": 10, "fee": 5}
    sale = {**buy, "side": "SELL", "price": 11}
    days = DAYS[:4]
    marks = {
        days[0]: mark("600001", 0, 5000),
        days[1]: mark("600001", 1100, 3995),
        days[2]: mark("600001", 1150, 3995),
        days[3]: mark("600001", 0, 5090),
    }
    a = mix.series(
        {"job": 1, "source": "daily", "phase": "development"},
        days,
        [5000, 5095, 5145, 5090],
        marks,
        [[buy], [], [sale]],
        [1, 1.1, 1.21, 1.32],
    )
    b = account(
        2, [6000, 6050, 6100, 6200], code="600001", days=DAYS[1:5], capital_outside=4900, index=[1, 1.1, 1.2, 1.3]
    )
    r = mix.compare(a, b)
    assert r["base"] == DAYS[1] and r["end"] == DAYS[3] and r["days"] == 2
    assert r["benchmark"] == pytest.approx(0.2) and r["combined"]["opening"] == 11095
    assert r["left"]["fees"] == 5 and r["left"]["fills"] == 1
    assert r["left"]["carried"] == 50 and r["left"]["traded"] == -55 and r["left"]["other"] == 0
    assert r["combined"]["pnl"] == 95 and r["combined"]["traded"] == -55
    assert r["risk"]["invested"] == 1 and r["risk"]["sharedDays"] == 1
    assert r["risk"]["meanOverlap"] == pytest.approx(1150 / 6050)
    assert r["rows"][0]["stocks"][0]["left"] == 100 and r["rows"][1]["overlap"] is None
    observed = mix.compare(a, b, since=days[2])
    assert observed["base"] == days[2] and observed["left"]["carried"] == 0
    with pytest.raises(ValueError, match="起点"):
        mix.compare(a, b, since=days[0])


def test_twenty_daily_returns_and_benchmark_relative_correlation_not_nav_correlation():
    x = [10000, 11000, 10300, 10600, 11500, 10700, 10100] * 3
    y = [20000, 20100, 19800, 20200, 20300, 20100, 20200] * 3
    idx = [3800 + i * (i % 4) for i in range(21)]
    r = mix.compare(account(1, x, index=idx), account(2, y, index=idx))

    def rates(seq):
        return [v / seq[i] - 1 for i, v in enumerate(seq[1:])]

    a, b, i = map(rates, (x, y, idx))
    assert r["dependence"]["rho"] == pytest.approx(correlation(a, b))
    assert r["dependence"]["rho"] != pytest.approx(correlation(x, y))
    assert r["dependence"]["excessRho"] == pytest.approx(
        correlation([v - i[n] for n, v in enumerate(a)], [v - i[n] for n, v in enumerate(b)])
    )
    assert r["combined"]["excess"] == pytest.approx((x[-1] + y[-1]) / 30000 - idx[-1] / idx[0])
    assert mix.compare(account(1, x, index=idx), account(2, x, code="600001", index=idx))["samePath"]


def test_flat_empty_and_single_day_exposure_never_mean_zero_correlation():
    x = account(1, [10000 + i for i in range(21)])
    flat = account(2, [1000] * 21)
    idle = account(3, [1000] * 21, capital_outside=1000)
    r = mix.compare(x, idle)
    assert r["risk"]["meanOverlap"] is None and r["risk"]["invested"] == 0
    assert "空仓" in r["dependence"]["reason"]
    assert "波动" in mix.compare(x, flat)["dependence"]["reason"]
    assert "10" in mix.dependence(r["rows"], [20, 1])["reason"]
    assert "双方" in mix.dependence(r["rows"], [0, 0])["reason"]


def test_inconsistent_prices_gaps_and_incompatible_books_are_rejected():
    a = account(1, [1100, 1200])
    for other in (
        account(1, [1100, 1200]),
        account(2, [1100, 1200], source="forward"),
        account(2, [1100, 1200], phase="holdout"),
        account(2, [1100, 1200], days=DAYS[1:3]),
        account(2, [1100, 1200], index=[1, 0.99]),
        account(2, [1101, 1200], code="600001"),
    ):
        with pytest.raises(ValueError):
            mix.compare(a, other)
    with pytest.raises(ValueError, match="连续"):
        account(2, [1000, 1000], days=[DAYS[0], DAYS[2]])
    with pytest.raises(ValueError, match="沪深"):
        account(2, [1000, 1000], index=[1, None])


def test_multi_asset_overlap_uses_smaller_equity_weights_including_cash():
    x = {
        "holdings": {"600001": 100, "600002": 100},
        "positionValues": {"600001": 1000, "600002": 3000},
        "equity": 5000,
    }
    y = {
        "holdings": {"600001": 200, "600002": 100, "600003": 100},
        "positionValues": {"600001": 2000, "600002": 3000, "600003": 4000},
        "equity": 10000,
    }
    r = mix.holdings(x, y)
    assert r["shared"] == 2 and r["total"] == 3 and r["overlap"] == pytest.approx(0.5)
    assert r["stocks"][0]["code"] == "600002"


def test_realized_net_reconciles_to_trade_and_holding_components_in_cents():
    levels = [10000 + i * 100 for i in range(21)]
    a = account(1, levels)
    b = account(2, list(reversed(levels)))
    r = mix.compare(a, b)
    assert r["combined"]["net"] == 0 and r["combined"]["drawdown"] == 0
    assert r["combined"]["carried"] == 0 and r["dependence"]["dailyVol"][2] == 0
    for k in mix.ACCOUNTS:
        assert money(sum(r[k][field] for field in ("carried", "traded", "other"))) == r[k]["pnl"]
        assert r[k]["drawdown"] == max(row[k]["drawdown"] for row in r["rows"])
    assert fmean(row["overlap"] for row in r["rows"]) == 0
