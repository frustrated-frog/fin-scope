from datetime import date
import json
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from finscope_market_data.paper import performance_ledger as ledger
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper import performance


def tick(day, equity, cash, held, events=(), hour="15:00", rights=0):
    values = {"600001": held} if held else {}
    return dict(at=f"2026-11-{day}T{hour}:00+08:00", equity=equity, cash=cash, positionValues=values,
                holdings={code: 10 for code in values}, receivable=rights, events=list(events), benchmark=123)


def test_review_reconciles_legacy_closes_in_one_read_without_touching_observed_marks(books):
    lab, bars = books
    calls = []
    lab.index_store.daily_history_as_of = lambda *args: calls.append(args) or bars
    points = [tick(day, 1000, 1000, 0) for day in (23, 24, 25, 26)]
    points[0].update(benchmarkSource="TDX_OFFICIAL_DAILY_PACKAGE", benchmark=1000)
    points[2].update(benchmarkSource="MISSING", benchmark=None)
    ledger.review_benchmarks(lab.index_store, {"crossIndexBase": 100}, 1000, points)
    assert calls == [("SH:000300", "2026-11-26", 4)]
    assert [p["benchmark"] for p in points] == [1000, 800, 880, None]
    assert "recordedBenchmark" not in points[0]
    assert points[1]["recordedBenchmark"] == 123 and points[2]["recordedBenchmark"] is None
    assert points[3]["benchmarkSource"] == "MISSING"
    assert performance.report(points, 1000, 0)["excess"] is None
    assert performance.report(points[:-1], 1000, 0)["excess"] == pytest.approx(.12)


def test_missing_anchor_never_restarts_benchmark_at_a_later_close(books):
    from datetime import datetime
    from finscope_market_data.paper import cross_live
    from finscope_market_data.paper.engine import new_book

    lab, bars = books
    book = new_book(1000)
    points = [cross_live.settle(book, {}, datetime(2026, 11, day, 15), 1000, index)
              for day, index in [(23, None), (24, 80)]]
    assert all(p["benchmark"] is None for p in points)
    assert book["crossIndexBaseDay"] == "2026-11-23" and "crossIndexBase" not in book
    bars[0].is_complete = False
    ledger.review_benchmarks(lab.index_store, book, 1000, points)
    assert all(p["benchmark"] is None for p in points)
    bars[0].is_complete = True
    ledger.review_benchmarks(lab.index_store, book, 1000, points)
    assert [p["benchmark"] for p in points] == [1000, 800]


def test_unavailable_index_storage_cannot_block_equity_or_carry_forward_a_level(books):
    import sqlite3

    def locked(*args):
        raise sqlite3.OperationalError("database is locked")

    lab, _ = books
    lab.index_store.daily_history_as_of = locked
    points = [tick(23, 1000, 1000, 0)]
    ledger.review_benchmarks(lab.index_store, {"crossIndexBase": 100}, 1000, points)
    assert points[0]["benchmark"] is None and points[0]["equity"] == 1000


@pytest.fixture
def books(tmp_path):
    lab = PaperLab(tmp_path / "test.db", None)
    buy = dict(code="600001", side="BUY", price=10, quantity=10, fee=2, action="成交")
    sell = dict(buy, side="SELL", price=12, fee=3)
    points = [tick(23, 1000, 1000, 0), tick(24, 998, 898, 100, [buy], "11:00"),
              tick(24, 1009, 898, 110, rights=1), tick(25, 1016, 1015, 0, [sell], rights=1),
              tick(26, 1099, 1098, 0, hour="11:00", rights=1)]
    history = dict(curve=points, fees=5, fills=2,
                   trades=[dict(e, at=p["at"]) for p in points for e in p["events"]])
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'fixture',?,?,?)",
                   (json.dumps(dict(capital=1000, rule=dict(name="测试"))), json.dumps(history), "2026-11-23"))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(1,'2026-11-23','{}','OK')")
        for p in points:
            db.execute("INSERT INTO paper_point VALUES(1,?,?)", (p["at"], json.dumps(p)))
    bars = [SimpleNamespace(trade_date="2026-11-" + str(day), close=close, is_complete=True, volume=50)
            for day, close in [(23, 100), (24, 80), (25, 88)]]
    lab.index_store = SimpleNamespace(daily_history_as_of=lambda *args: bars)
    return lab, bars


@pytest.mark.parametrize("source", ["HISTORY", "FORWARD"])
def test_same_capital_benchmark_and_fill_accounting_on_both_ledgers(books, source):
    lab, _ = books
    r = ledger.analyze(lab, 1, source)
    assert r["state"] == "READY" and r["closing"] == 1016 and r["end"] == "2026-11-25"
    assert (r["net"], r["market"], r["gap"]) == (16, -120, 136)
    assert sum(row["gap"] for row in r["rows"]) == r["gap"]
    a, b = r["rows"]
    assert a["cash"] == 898 and a["stocks"][0]["net"] == 8 and a["rights"] == 1
    assert b["stocks"][0]["closingValue"] == 0 and b["stocks"][0]["net"] == 7
    for row in r["rows"]:
        assert sum(s["net"] for s in row["stocks"]) + row["rights"] + row["residual"] == row["net"]
    sub = ledger.analyze(lab, 1, source, date(2026, 11, 24), date(2026, 11, 25))
    assert sub["opening"] == 1009 and sub["market"] == 100.90 and sub["fees"] == 3
    assert sub["gap"] == -93.90


def test_index_gaps_and_duplicate_prices_do_not_fabricate_daily_or_period_excess(books):
    lab, bars = books
    bars.append(bars[1])  # ambiguous middle observation, endpoints still sufficient
    r = ledger.analyze(lab, 1, "HISTORY")
    assert r["covered"] == 0 and r["gap"] == 136 and all(row["gap"] is None for row in r["rows"])
    bars[0].is_complete = False
    r = ledger.analyze(lab, 1, "HISTORY")
    assert r["market"] is None and r["gap"] is None and r["net"] == 16


def test_fee_only_trade_preserves_interval_and_fee_without_stock_attribution(books):
    lab, _ = books
    with lab.db() as db:
        db.execute("""UPDATE paper_version SET history=json_remove(history,'$.trades[0].price')""")
    r = ledger.analyze(lab, 1, "HISTORY")
    assert (r["net"], r["fees"], r["gap"]) == (16, 5, 136)
    assert r["rows"][0]["stocks"] is None and r["rows"][0]["residual"] is None
    assert r["rows"][1]["stocks"][0]["net"] == 7


def test_missing_mark_fees_or_close_is_explicit(books):
    lab, _ = books
    with lab.db() as db:
        db.execute("""UPDATE paper_version SET history=json_remove(history, '$.trades', '$.curve[2].positionValues')""")
        db.execute("""DELETE FROM paper_point WHERE substr(at,1,10)='2026-11-24' AND substr(at,12,5)='15:00'""")
    hist = ledger.analyze(lab, 1, "HISTORY")
    assert hist["fees"] is None and hist["rows"][0]["stocks"] is None and hist["rows"][0]["residual"] is None
    forward = ledger.analyze(lab, 1, "FORWARD")
    assert len(forward["rows"]) == 1 and not forward["rows"][0]["daily"]
    assert forward["fees"] == 5 and forward["rows"][0]["residual"] == 0
    with pytest.raises(HTTPException):
        ledger.analyze(lab, 1, "FORWARD", date(2026, 11, 24))
    with pytest.raises(HTTPException):
        ledger.analyze(lab, 1, "HISTORY", date(2026, 11, 25), date(2026, 11, 24))
    with pytest.raises(HTTPException):
        ledger.analyze(lab, 999, "FORWARD")
    assert ledger.analyze(lab, 1, "FORWARD", end=date(2026, 11, 23))["state"] == "INSUFFICIENT_CLOSES"


def test_account_ranking_limits_fees_to_selected_closes_and_excludes_dividends(books, monkeypatch):
    from finscope_market_data.paper import opportunity_terminal as terminal
    lab, _ = books
    curve = [dict(day=f"2026-11-{d}", net=n, weight=0.2, fees=f) for d, n, f in
             [(23, 0, 5), (24, -.003, 10), (25, -.004, 13)]]
    account = dict(id="A03/fixed", title="对照", capital=1000, lifecycle="RUNNING", release="v1", curve=curve)
    monkeypatch.setattr(terminal, "snapshot", lambda root: dict(accounts=[account]))
    r = terminal.leaderboard(lab, "2026-11-23", "2026-11-24")
    assert r["benchmark"] == pytest.approx(-.2)
    paper, alpha = r["rows"]
    assert paper["equity"] == [1000, 1009] and paper["days"] == 2
    assert paper["weight"] == pytest.approx(110 / 1009)
    assert paper["since"] == pytest.approx(.009)
    assert paper["feeRate"] == .002 and paper["beforeFees"] == .011
    assert alpha["fees"] == 5 and alpha["beforeFees"] == pytest.approx(.002)
    assert alpha["excess"] == pytest.approx(.197)
    r = terminal.leaderboard(lab, "2026-11-24", "2026-11-25")
    assert [a["fees"] for a in r["rows"]] == [3, 3]
    assert r["rows"][0]["feeRate"] == pytest.approx(3 / 1009)


def test_account_ranking_handles_missing_marks_fees_and_zero_equity(books, monkeypatch):
    from finscope_market_data.paper import opportunity_terminal as terminal
    lab, bars = books
    monkeypatch.setattr(terminal, "snapshot", lambda root: dict(accounts=[]))
    with lab.db() as db:
        db.execute("UPDATE paper_point SET point=json_remove(point,'$.events') WHERE at LIKE '2026-11-24T11:%'")
    row = terminal.leaderboard(lab)["rows"][0]
    assert row["feeRate"] is None and row["beforeFees"] is None and row["net"] == pytest.approx(.016)
    bars.clear()
    row = terminal.leaderboard(lab)["rows"][0]
    assert row["excess"] is None and row["reason"] == "区间基准不完整"
    with lab.db() as db:
        db.execute("UPDATE paper_point SET point=json_set(point,'$.equity',0) WHERE at LIKE '2026-11-23%'")
    assert terminal.leaderboard(lab)["rows"][0]["reason"] == "期初收盘权益须为正数"


def test_ranking_default_is_five_returns_and_detects_market_gaps(books, monkeypatch):
    from finscope_market_data.paper import opportunity_terminal as terminal
    lab, bars = books
    monkeypatch.setattr(terminal, "snapshot", lambda root: dict(accounts=[]))
    with lab.db() as db:
        for day in (18, 19, 20, 26):
            p = tick(day, 1000, 1000, 0)
            db.execute("INSERT INTO paper_point VALUES(1,?,?)", (p["at"], json.dumps(p)))
            bars.append(SimpleNamespace(trade_date=p["at"][:10], close=100, is_complete=True, volume=10))
    r = terminal.leaderboard(lab)
    assert r["start"] == "2026-11-19" and r["end"] == "2026-11-26" and len(r["days"]) == 6
    assert r["rows"][0]["fees"] == 5
    with lab.db() as db:
        db.execute("DELETE FROM paper_point WHERE at LIKE '2026-11-23%'")
    assert terminal.leaderboard(lab)["rows"][0]["reason"] == "共同区间有交易日缺口"


def test_ranking_suggests_only_a_contiguous_suffix_and_does_not_change_the_requested_dates(books, monkeypatch):
    from finscope_market_data.paper import opportunity_terminal as terminal
    lab, _ = books
    curve = [dict(day=f"2026-11-{d}", net=0, weight=0, fees=0) for d in (24, 25)]
    account = dict(id="A03/fixed", title="对照", capital=1000, lifecycle="RUNNING", release="v1", curve=curve)
    monkeypatch.setattr(terminal, "snapshot", lambda root: dict(accounts=[account]))
    report = terminal.leaderboard(lab)
    row = report["rows"][-1]
    assert report["start"] == "2026-11-23" and "net" not in row
    assert row["resumeFrom"] == "2026-11-24" and "2026-11-23" in row["reason"]
    assert all(not a["reason"] for a in terminal.leaderboard(lab, row["resumeFrom"])["rows"])
    curve[-1]["stale"] = ["600001"]
    assert terminal.leaderboard(lab)["rows"][-1]["resumeFrom"] is None
