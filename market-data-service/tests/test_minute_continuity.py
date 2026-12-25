"""Bounded polling evidence must not turn a missing quote into a simulated trade."""

import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from finscope_market_data.paper import lab as module
from finscope_market_data.paper import minute_continuity as continuity
from finscope_market_data.paper import minute_poll, minute_review, momentum_execution

BEFORE = datetime.fromisoformat("2026-12-17T10:22:32+08:00")
AFTER = BEFORE.replace(minute=37, second=49)
CLOSE = BEFORE.replace(minute=25, second=0)
DAY = "2026-12-17"


async def test_actual_tick_records_only_adjacent_clock_delta_and_review_reports_the_gap(monkeypatch, tmp_path):
    lab = module.PaperLab(tmp_path / "lab.db", lambda: None)
    now = BEFORE
    monkeypatch.setattr(module, "stamp", lambda: now)
    monkeypatch.setattr(continuity, "_sample", Mock(side_effect=[(1000 * 10**9, 500 * 10**9),
                                                                (1917 * 10**9, 517 * 10**9)]))
    await lab.tick()
    now = AFTER
    await lab.tick()
    with lab.db() as db:
        assert [tuple(row) for row in db.execute("SELECT * FROM paper_minute_elapsed")] == [
            (AFTER.isoformat(), BEFORE.isoformat(), 900000)
        ]
        audit = minute_review.review(db, DAY, as_of=AFTER)
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
    missed = {m["at"]: m["window"] for m in audit["missing"]}
    assert missed["10:25"] == {
        "at": CLOSE.isoformat(), "polls": 0, "previous": BEFORE.isoformat(), "next": AFTER.isoformat(),
        "suspendedMs": 900000,
    }
    assert missed["10:35"]["polls"] == 1 and missed["10:35"]["firstPoll"] == AFTER.isoformat()
    assert "suspendedMs" not in missed["10:35"]


@pytest.mark.parametrize(("stamp", "reading"), [
    (AFTER, None), (AFTER, (10**9, 0)), (AFTER, (917 * 10**9, 918 * 10**9)),
    (BEFORE, (0, 0)), (AFTER.replace(hour=13), (11717 * 10**9, 0)),
    (AFTER + timedelta(days=1), (87317 * 10**9, 0)),
])
def test_do_not_infer_sleep_from_missing_or_incompatible_clocks_or_across_sessions(monkeypatch, stamp, reading):
    observer = continuity.PollClock()
    monkeypatch.setattr(continuity, "_sample", Mock(side_effect=[(0, 0), reading]))
    assert observer.measure(BEFORE) is None
    assert observer.measure(stamp) is None


def test_measurement_uses_darwin_elapsed_and_uptime_and_degrades_without_support(monkeypatch):
    readings = Mock(side_effect=[100, 70, OSError("clock unavailable")])
    monkeypatch.setattr(continuity, "time", SimpleNamespace(
        CLOCK_MONOTONIC_RAW=1, CLOCK_UPTIME_RAW=2, clock_gettime_ns=readings,
    ))
    monkeypatch.setattr(continuity, "sys", SimpleNamespace(platform="linux"))
    assert continuity._sample() is None
    monkeypatch.setattr(continuity, "sys", SimpleNamespace(platform="darwin"))
    assert continuity._sample() == (100, 70)
    assert continuity._sample() is None


def test_legacy_archive_reports_only_observed_starts_and_respects_freshness_boundaries(tmp_path):
    with sqlite3.connect(tmp_path / "old.db") as db:
        assert continuity.read(db, DAY, DAY) == {}
        db.executescript(minute_poll.SCHEMA)
        for start in (BEFORE, AFTER, AFTER.replace(hour=13), AFTER + timedelta(days=1)):
            minute_poll.start(db, start)
        trace = continuity.trace(continuity.read(db, DAY, DAY), CLOSE)
        assert trace == {"at": CLOSE.isoformat(), "polls": 0, "previous": BEFORE.isoformat(), "next": AFTER.isoformat()}
        db.executescript(continuity.SCHEMA)
        db.execute("INSERT INTO paper_minute_elapsed VALUES(?,?,?)", (AFTER.isoformat(), BEFORE.isoformat(), 900000))
        minute_poll.start(db, CLOSE + timedelta(seconds=2))
        minute_poll.start(db, CLOSE + timedelta(minutes=5, microseconds=1))
        assert "suspendedMs" not in continuity.trace(continuity.read(db, DAY, DAY), CLOSE)
        for start in (CLOSE + timedelta(seconds=3), CLOSE + timedelta(minutes=5)):
            minute_poll.start(db, start)
        sample = continuity.read(db, DAY, DAY)
    assert continuity.trace(sample, CLOSE) == {
        "at": CLOSE.isoformat(), "polls": 2, "firstPoll": (CLOSE + timedelta(seconds=3)).isoformat(),
    }
    assert continuity.trace(sample, CLOSE.replace(hour=11)).get("next") is None


def test_exactly_aligned_orders_can_have_two_closes_and_lunch_does_not_extend_the_deadline():
    def clocks(available):
        return [w["at"][11:16] for w in continuity.expired_windows({}, DAY + "T" + available + "+08:00")]

    assert clocks("10:15:00") == ["10:20", "10:25"]
    assert clocks("10:15:00.000001") == ["10:25"]
    assert clocks("11:25:00") == ["11:30"]
    assert clocks("11:25:01") == []
    assert clocks("14:55:01") == []


def test_only_resolved_out_of_window_orders_receive_diagnostics():
    order = {"available": "2026-12-17T10:15:13+08:00"}
    expired = {**order, "rejected": "超时", "resolved": AFTER.isoformat()}
    denied = {**order, "rejected": "预算不足", "resolved": CLOSE.isoformat()}
    members = [order, expired, denied, {"gate": "已持仓"}]
    momentum_execution._attach_windows({"one": {"members": members}}, {})
    assert expired["windows"] == [{"at": CLOSE.isoformat(), "polls": 0}]
    assert all("windows" not in row for row in (order, denied, members[-1]))
