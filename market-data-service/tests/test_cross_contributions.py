import json
import sqlite3
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_contributions, cross_managed


def mark(day, equity, holdings, events=None, hour="15:00"):
    return dict(at=f"2026-12-{day:02}T{hour}:00+08:00", equity=equity, events=events or [],
                positionValues=holdings, holdings=dict.fromkeys(holdings, 100), receivable=0.)


def trade(code, price, side="BUY"):
    return dict(action="成交", side=side, code=code, quantity=100, price=price, fee=5.)


def test_trade_review_separates_scale_out_reentry_and_unrealized_gains():
    points = [mark(1, 10095, {"A": 1100}, [trade("A", 10.)]),
              mark(2, 9990, {"A": 2000}, [trade("A", 10.)]),
              mark(3, 9985, {"A": 1000}, [trade("A", 10., "SELL")]),
              mark(4, 9980, {}, [trade("A", 10., "SELL")]),
              mark(7, 10075, {"A": 1100}, [trade("A", 10.)])]
    report = cross_contributions.trade_review(points, 10000)
    assert report["closed"] == report["turnedLoss"] == report["feeLoss"] == 1
    assert report["worst"][0]["giveback"] == 115
    assert report["closedNet"] == -20 and report["openNet"] == 95 and report["unallocated"] == 0
    assert report["wins"] == report["lossFromEntry"] == 0
    points[-1]["unresolvedActions"] = ["A"]
    assert "reason" in cross_contributions.trade_review(points, 10000)


def test_daily_ownership_changes_sale_and_fees_are_counted_once():
    main = [mark(1, 9995, {"A": 1000}, [trade("A", 10.)], "09:35"), mark(1, 10095, {"A": 1100}),
            mark(2, 10190, {}, [trade("A", 12., "SELL")])]
    control = [mark(1, 9895, {"B": 900}, [trade("B", 10.)]),
               mark(2, 9990, {"A": 1200, "B": 900}, [trade("A", 11.)])]
    report = cross_contributions.compare([main, control], 10000, {"2026-12-01": 1., "2026-12-02": 1.05})
    assert report["exposureEffect"] == 10.
    assert (report["onlyStrategy"], report["onlyControl"], report["shared"]) == (95., 105., 0.)
    assert report["net"] == 200 and report["residual"] == report["feeEffect"] == 0
    assert report["stocks"][0]["code"] == "B"
    compact = cross_contributions.compact(report, {"B": "乙"}, 1)
    assert compact["stocks"][0]["name"] == "乙" and compact["other"] == 95 and compact["remaining"] == 1
    assert len(report["stocks"]) == 2


def test_forward_cutoff_common_close_and_incomplete_marks():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE paper_point(id,at,point)")
    legs = [dict(id=i, control=i == 2, capital=10000) for i in (2, 1)]
    assert "等待" in cross_contributions.forward(db, legs)["reason"]
    for i, row in [(1, mark(1, 10095, {"A": 1100}, [trade("A", 10.)])), (2, mark(1, 10000, {})),
                   (1, mark(2, 10195, {"A": 1200})), (1, mark(3, 10295, {"A": 1300})), (2, mark(3, 10000, {}))]:
        db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, row["at"], json.dumps(row)))
    partial = cross_contributions.forward(db, legs, "2026-12-02T15:00:00+08:00")
    assert partial["net"] == 95 and partial["feeEffect"] == -5 and partial["end"] == "2026-12-01"
    assert "日期不一致" in cross_contributions.forward(db, legs)["reason"]
    for change in (dict(stale=["A"]), dict(positionValues={}), dict(events=[dict(action="成交", fee=1)])):
        point = mark(1, 10000, {"A": 100})
        point.update(change)
        assert "不完整" in cross_contributions.compare([[point], [mark(1, 10000, {})]], 10000)["reason"]


def test_supplement_requires_identical_orders_and_equity(monkeypatch):
    sample = dict(curve=[["2026-12-01"]], decisions={})
    archive = dict(indexCurve={}, curve=[], orders=[{}], controlOrders=[], strategy={}, control={}, capital=10000)
    study = dict(portfolioAware=True, development=sample,
                 dailyExecution=dict(method="TDX_DAILY_OPEN_TARGET_V2", development=archive))
    monkeypatch.setattr(cross_managed.cross_daily_execution, "DailyTape", lambda *a: SimpleNamespace())
    monkeypatch.setattr(cross_managed.cross_execution, "replay", lambda *a, **kw: dict(archive, orders=[]))
    with pytest.raises(ValueError, match="不一致"):
        cross_managed.supplement(None, study)
    assert "contributions" not in archive


def test_intraday_events_and_cash_income_do_not_double_count_or_use_future_marks():
    buy = dict(trade("A", 10.), executionOpen=9.99)
    sell = dict(trade("A", 10.2, "SELL"), stampTax=.51, fee=5.51, executionOpen=10.21)
    points = [mark(1, 9995, {"A": 1000}, [buy], "09:35"), mark(1, 9985, {"A": 990}),
              dict(mark(2, 10055, {"A": 1050}), earnedCash={"A": 10.}, receivable=10.),
              mark(3, 10019.49, {}, [sell]), mark(4, 10019.49, {}),
              mark(7, 10014.49, {"A": 1000}, [buy], "09:35")]
    panel = SimpleNamespace(opening=lambda d, c: 10., close=lambda d, c: 11.)
    report = cross_contributions.trade_review(points, 10000, panel=panel, detail=True)
    row, = report["trades"]
    assert row["net"] == 19.49 and row["peak"] == 55 and row["trough"] == -15
    assert row["giveback"] == 35.51 and row["dividends"] == 10 and report["unallocated"] == 0
    assert row["tax"] == .51 and row["commission"] == 10 and row["slippage"] == 2
    assert row["entryChange"] == [None, 0., 0., None]
    assert row["afterExit"] == [.1, None, None]
    assert "reason" in cross_contributions.trade_review([points[1], points[3]], 10000)


def test_switch_observations_exclude_partial_baskets_and_unknown_marks():
    from finscope_market_data.paper.cross_trade_path import observations

    days = ["2026-12-01", "2026-12-02", "2026-12-03"]
    panel = SimpleNamespace(opening=lambda d, c: 10., close=lambda d, c: {"A": 9., "B": 11., "C": None}[c])
    rows = [dict(code="A", start=days[0], end=days[1]), dict(code="B", start=days[1]),
            dict(code="C", start=days[1])]
    switch, = observations(rows, days, panel, {days[0]: "B"})
    assert switch["bought"] == [None] * 3 and switch["held"][0] == -.1 and switch["missed"][0] == .1
    assert "afterExit" not in rows[1]


def test_ex_date_attributes_verified_income_with_the_same_rounding_as_the_book():
    recorder = cross_contributions.Recorder()
    day = "2026-12-01"
    book = dict(positions={}, entitlements={"key": dict(code="A", shares=100, day=day,
                events=[dict(dividend_per_share=.10005, recognized=True), dict(dividend_per_share=1.)])})
    recorder.record(0, day, book, mark(1, 10000, {}), [])
    assert recorder.points[0][0]["earnedCash"] == {"A": 10.01}


def test_no_positive_close_means_entry_loss_not_giveback():
    points = [mark(1, 9985, {"A": 990}, [trade("A", 10.)]), mark(2, 9970, {}, [trade("A", 9.8, "SELL")])]
    result = cross_contributions.trade_review(points, 10000)
    assert result["lossFromEntry"] == 1 and result["giveback"] == 0
    assert "path" not in result["worst"][0]
