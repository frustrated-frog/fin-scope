from datetime import datetime, timedelta
import sqlite3
from types import SimpleNamespace

from finscope_market_data.paper import entry_window_study as study


def prices(at, count, opening=10.):
    return {at + timedelta(minutes=5*i): SimpleNamespace(open=opening, close=opening+.05, high=opening+.1,
                                                           low=opening-.1, volume=100000)
            for i in range(count)}


def test_exact_exit_and_no_trade_until_after_confirmation(monkeypatch):
    first = datetime.fromisoformat("2026-12-01T09:35:00")
    next_day = first + timedelta(days=1)
    bars = {str(first.date()): prices(first, 13), str(next_day.date()): prices(next_day, 1, 11.)}
    monkeypatch.setattr(study, "historical_bars", lambda db, code, day: bars[day])
    orders = [dict(action="成交", side="BUY", code="600001", available="2026-12-01T09:30", quantity=300, budget=3333.33),
              dict(action="成交", side="SELL", code="600001", available="2026-12-02T09:30", quantity=300)]
    with sqlite3.connect(":memory:") as db:
        row = study.compare("A03", orders, db)
    [case] = row["cases"]
    assert case["decision"] == "2026-12-01T09:55:00"
    assert case["barEnd"] == "2026-12-01T10:05:00"
    assert case["opening"] == case["alternative"] and case["opening"] > 0
    del bars[str(first.date())][first + timedelta(minutes=15)]
    with sqlite3.connect(":memory:") as db:
        row = study.compare("A03", orders, db)
    assert row["covered"] == 0 and row["excluded"] == {"缺后续确认窗口": 1}
