import sqlite3
import json
from types import SimpleNamespace
from finscope_market_data.paper.alpha_trials import opening, replay, gate, CAPITALS


def test_confirmation_requires_contiguous_bars_and_uses_following_open():
    db = sqlite3.connect(":memory:")
    day = "2026-10-26"
    for table in ("overnight_historical_minute", "overnight_minute"):
        db.execute(f"create table {table}(code, ended_at, payload)")
    for minute in (35, 45, 50, 40):
        bar = dict(
            open=11 if minute == 50 else 10, high=12, low=9, close=9 if minute == 50 else 11, amount=120000
        )
        db.execute(
            "insert into overnight_minute values(?,?,?)",
            ("600001.SH", f"{day}T09:{minute}:00", json.dumps(bar)),
        )
        if minute == 50:
            assert opening(db, "600001", day, 10) == (None, None)
    confirmed, entry = opening(db, "600001", day, 10)
    assert confirmed and entry.open == 11


def test_stop_exits_at_next_open_and_sparse_trial_fails_gate():
    days = ["2026-10-23", "2026-10-26", "2026-10-27"]
    groups = [(0.1, "行业", True, [("600001", 0.01, 0.01, 1.2, 0.05)])]
    bars = [
        SimpleNamespace(open=o, high=11, low=8, close=c, volume=1e6)
        for o, c in ((10, 10), (10, 9), (8.9, 10))
    ]
    panel = SimpleNamespace(
        names={},
        index={d: dict(close=100) for d in days},
        days=days,
        prices={d: {"600001": b} for d, b in zip(days, bars)},
        groups={d: groups for d in days},
    )
    rows = [
        replay(panel, days[1:], key, cap) for cap in CAPITALS for key in ("catch", "hold", "peer", "lead")
    ]
    row = rows[0]
    assert row["orders"][1]["executionOpen"] == 8.9
    assert row["orders"][1]["note"] == "收盘触发止损"
    assert row["fees"] > 10 and row["net"] < 0
    assert "完整交易不足" in gate(rows, "catch")[0]
