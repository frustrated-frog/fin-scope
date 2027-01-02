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
    part = replay(panel, days[1:2], "catch", CAPITALS[0])
    assert replay(panel, days[2:], "catch", CAPITALS[0], resume=part) == row


def test_formula_is_numeric_only():
    import pytest
    from finscope_market_data.paper.alpha_formula import compile_score

    f = compile_score("max(r1, 0)/vol if 0 < risk < .02 else 0")
    assert f(dict(risk=0.01, r1=0.03, vol=2)) == 0.015
    assert f(dict(risk=0.01, r1=0.03, vol=0)) == 0
    for expr in ("r1.real", "r1**999", "r1[0]", "r1+open(1)", "future", "10"):
        with pytest.raises(ValueError):
            compile_score(expr)


def test_archive_settlement_keeps_old_proposals_without_authoring(tmp_path, monkeypatch):
    from finscope_market_data.paper import alpha_daily as archive

    path = tmp_path / "alpha-daily"
    path.mkdir()
    saved = {"spec": {"title": "趋势"}}
    archive.save(path / "2026-12-02.json", saved)
    archive.save(tmp_path / "alpha-baseline.json", {})
    monkeypatch.setattr(archive, "Panel", lambda _, end: SimpleNamespace(days=[end]))
    archive.settle_archive(tmp_path, "2026-12-31", "2026-12-30")
    assert [archive.get(f) for f in path.iterdir()] == [saved]
    assert archive.get(tmp_path / "alpha-status.json")["scope"] == "ARCHIVE"


def test_live_open_missed_day_never_creates_fills(monkeypatch):
    from finscope_market_data.paper import alpha_open

    days = ["2026-11-30", "2026-12-01", "2026-12-02"]
    panel = SimpleNamespace(
        days=days[:2],
        names={},
        index={d: dict(close=100) for d in days},
        prices={d: {"600001": SimpleNamespace(close=10)} for d in days},
    )
    record = dict(enabled=days[0], results={}, spec=dict(stop=6, days=10, title="测试"))
    monkeypatch.setattr(alpha_open, "candidates", lambda *_: [("600001", "甲", None, "测试")])
    alpha_open.prepare(panel, record, days[1], days[1] + "T09:30:00")
    assert "plan" not in record
    alpha_open.prepare(panel, record, days[1], days[1] + "T08:00:00")
    plan = record["plan"]
    assert not alpha_open.match(plan, {})["ai"]["book"]["fills"]
    trade = alpha_open.match(plan, {"600001": SimpleNamespace(open=9.8, volume=20000, high=10, low=9.5)})
    assert plan["accounts"]["ai"]["book"]["fills"] == 0
    panel.days = days
    row = replay(panel, days[1:], "ai", 10000, record["spec"], settlements={days[1]: trade})
    assert row["fills"] == 1 and row["orders"][0]["quantity"] == 300 and row["net"] > 0
