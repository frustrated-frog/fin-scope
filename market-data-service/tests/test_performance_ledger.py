from datetime import date
import json
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from finscope_market_data.paper import performance_ledger as ledger
from finscope_market_data.paper.lab import PaperLab


def tick(day, equity, cash, held, events=(), hour="15:00", rights=0):
    values = {"600001": held} if held else {}
    return dict(at=f"2026-11-{day}T{hour}:00+08:00", equity=equity, cash=cash, positionValues=values,
                holdings={code: 10 for code in values}, receivable=rights, events=list(events), benchmark=123)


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
