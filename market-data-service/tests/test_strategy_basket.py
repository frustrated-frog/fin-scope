from datetime import date, timedelta
import json

from fastapi import HTTPException
import pytest
from pydantic import ValidationError
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper import strategy_basket as basket


def query(mode="HISTORY", weights=(5000, 5000), day=None):
    return basket.Basket(
        mode=mode,
        day=day,
        sleeves=[
            basket.Sleeve(version=i, bps=w) for i, w in enumerate(weights, start=1)
        ],
    )


@pytest.fixture
def lab(tmp_path):
    result = PaperLab(tmp_path / "paper.db", None)
    with result.db() as db:
        for i, growth in [(1, 1.1), (2, 0.9)]:
            days = [
                "2026-11-16",
                "2026-11-17",
                "2026-11-18",
                "2026-11-19",
                "2026-11-20",
                "2026-11-23",
            ]
            curve = [
                dict(at=d + "T15:00:00+08:00", equity=10000 * growth**n)
                for n, d in enumerate(days)
            ]
            spec = dict(rule=dict(name=str(i)), capital=10000)
            trades = [
                dict(action="成交", at=days[0] + "T10:00", fee=100),
                dict(action="成交", at=days[-1] + "T10:00", fee=5),
            ]
            hist = dict(curve=curve, fills=2, fees=105, trades=trades)
            db.execute(
                "INSERT INTO paper_version VALUES(?,?,?,?,?)",
                (i, str(i), json.dumps(spec), json.dumps(hist), days[0]),
            )
    return result


def test_frozen_units_fees_and_drawdown_reconcile(lab):
    result = basket.analyze(lab, query(weights=(2500, 7500)))
    last = result["curve"][-1]
    assert last["nav"] == pytest.approx(0.25 * 1.1**5 + 0.75 * 0.9**5)
    assert sum(s["final"] for s in result["sleeves"]) == pytest.approx(1)
    assert sum(s["contribution"] for s in result["sleeves"]) == pytest.approx(
        last["nav"] - 1
    )
    assert sum(s["feeRate"] for s in result["sleeves"]) == pytest.approx(0.0005)
    for period in [result["drawdown"], result["week"]]:
        assert sum(period["contributions"]) == pytest.approx(period["change"])
    assert result["exposure"]["missing"] == [1, 2]
    assert result["exposure"]["cash"] is None


def test_common_gaps_do_not_create_daily_or_weekly_returns(lab):
    with lab.db() as db:
        db.execute(
            "UPDATE paper_version SET history=json_remove(history,'$.curve[2]') WHERE id=2"
        )
    r = basket.analyze(lab, query())
    assert r["common"] == 5 and r["dailySamples"] == 3 and r["week"] is None
    assert r["sleeves"][1]["missing"] == ["2026-11-18"]
    with pytest.raises(HTTPException):
        basket.analyze(lab, query(day="2026-11-18"))


def test_forward_overlap_and_missing_closes(lab):
    with lab.db() as db:
        for i in (1, 2):
            db.execute(
                "INSERT INTO paper_account(id,started,book,status) VALUES(?,?,?,?)",
                (i, "2026-11-19", "{}", "OK"),
            )
            for j in range(2):
                stamp = str(date(2026, 11, 19) + timedelta(days=j)) + "T15:00:00+08:00"
                p = dict(
                    at=stamp,
                    equity=10000,
                    cash=6000,
                    holdings={"A": 100},
                    receivable=0,
                    positionValues={"A": 4000},
                    events=[],
                )
                db.execute(
                    "INSERT INTO paper_point VALUES(?,?,?)", (i, stamp, json.dumps(p))
                )
    r = basket.analyze(lab, query("FORWARD"))
    assert r["common"] == 2 and r["pairs"][0]["rho"] is None
    assert r["exposure"]["holdings"][0]["parts"] == {"1": 0.2, "2": 0.2}
    assert r["exposure"]["cash"] == 0.6
    with lab.db() as db:
        db.execute("DELETE FROM paper_point WHERE id=1")
    assert basket.analyze(lab, query("FORWARD"))["common"] == 0


def test_persistent_configuration_is_order_independent(lab):
    q = query()
    saved = basket.save(lab, q)
    q.sleeves.reverse()
    assert basket.save(lab, q) == saved
    assert basket.catalog(lab)["saved"] == [saved]
    with pytest.raises(ValidationError):
        query(weights=(5000, 4000))
    with pytest.raises(ValidationError):
        basket.Basket(mode="HISTORY", sleeves=[q.sleeves[0]] * 2)


def test_historical_marks_reconcile_and_identify_carried_price(lab, monkeypatch):
    prices = {
        "bars": {"A": [["2026-11-16T15:00:00+08:00", 10, 10, 10, 10, 100, 1000, False]]}
    }
    monkeypatch.setattr(lab.jobs, "snapshot_payload", lambda _: prices)
    fill = dict(
        at="2026-11-16T14:55:00+08:00",
        code="A",
        side="BUY",
        price=10,
        quantity=100,
        fee=5,
    )
    series = dict(
        fees={},
        snapshots=["test"],
        capital=10000,
        fills=[fill],
        closes={"2026-11-17": {"equity": 9995}},
    )
    assert basket.historical_holdings(lab, series, "2026-11-17") == (
        {"A": 1000},
        8995,
        0,
        {"A"},
    )
    series["closes"]["2026-11-17"]["equity"] += 1
    assert basket.historical_holdings(lab, series, "2026-11-17") is None
    fill["side"] = "SELL"
    assert basket.historical_holdings(lab, series, "2026-11-17") is None


def test_factor_risk_uses_closing_nav_and_distinguishes_ledgers_and_fixed_units(lab):
    from types import SimpleNamespace
    from finscope_market_data.forecast.trading_calendar import next_session
    from finscope_market_data.paper.ledger_factor_risk import analyze

    days = [date(2026, 3, 2)]
    for _ in range(31):
        days.append(next_session(days[-1]))
    prices, bars, levels = [], [], [100., 100., 100.]
    curves = [[], [], []]
    for i, day in enumerate(days):
        change = (.01, -.02, .005)[i % 3]
        prices.append((prices[-1] * (1 + change)) if i else 100.)
        bars.append(SimpleNamespace(trade_date=str(day), close=prices[-1], volume=10, adjustment="NONE", is_complete=True))
        for j, beta in enumerate((2., -.5, .25)):
            if i:
                levels[j] *= 1 + beta * change
            curves[j].append(dict(at=f"{day}T15:00:00+08:00", equity=levels[j], events=[]))
    lab.index_store = SimpleNamespace(daily_history_as_of=lambda key, end, limit: bars)
    with lab.db() as db:
        for version in (1, 2):
            history = dict(curve=curves[version-1], trades=[], fills=0, fees=0)
            db.execute("UPDATE paper_version SET history=? WHERE id=?", (json.dumps(history), version))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(1,?,?,?)", (str(days[0]), "{}", "OK"))
        for p in curves[2]:
            db.execute("INSERT INTO paper_point VALUES(1,?,?)", (p["at"], json.dumps(p)))
        early = dict(at=f"{days[-1]}T14:55:00+08:00", equity=1)
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (early["at"], json.dumps(early)))
    hist = analyze(lab, 1, "HISTORY", None)
    forward = analyze(lab, 1, "FORWARD", days[-2])
    assert hist["n"] == 31 and hist["factors"][0]["beta"] == pytest.approx(2)
    assert forward["n"] == 30 and forward["factors"][0]["beta"] == pytest.approx(.25)
    group = basket.analyze(lab, query())
    from numpy import cov, diff, var
    nav = [p["nav"] for p in group["curve"]]
    x = diff(prices) / prices[:-1]
    expected = cov(diff(nav) / nav[:-1], x)[0, 1] / var(x, ddof=1)
    assert group["factorModel"]["factors"][0]["beta"] == pytest.approx(expected)
    assert analyze(lab, 1, "HISTORY", days[5])["state"] == "INSUFFICIENT_DATA"
    with pytest.raises(HTTPException):
        analyze(lab, 2, "FORWARD", None)
