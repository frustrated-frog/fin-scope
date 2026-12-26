"""Acceptance counts come from real attempt, point and receipt formats, without strategy replay."""
import json
import zlib
from datetime import UTC, timedelta

import pytest
from test_closed_minute_routes import PREVIOUS, TARGET, routing
from test_minute_acceptance import AFTER, DAY, companion, pause_after_close
from test_minute_freshness import A, END, account

from finscope_market_data.paper import lab as module
from finscope_market_data.paper import minute_evidence, minute_execution, minute_poll
from finscope_market_data.paper.engine import INTERVAL
from finscope_market_data.paper.minute_poll import AccountOutcome
from finscope_market_data.providers.base import ProviderError


def capture(db, through="15:00", now=AFTER):
    before = db.total_changes
    snapshot = minute_evidence.capture(db, DAY, through, now.astimezone(UTC))
    assert db.total_changes == before
    return snapshot


def evaluate(db, through="15:00", now=AFTER):
    return minute_execution.evaluate(capture(db, through, now))


@pytest.fixture
async def committed(tmp_path, monkeypatch):
    now = END + timedelta(seconds=10)
    router, _ = routing(tmp_path, [PREVIOUS], [TARGET])
    router._now_provider = lambda: now
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        pause_after_close(db)
        yield db
    await router.aclose()


async def test_cached_quote_was_blocked_before_success_not_used_in_a_decision(tmp_path, monkeypatch):
    now = END + timedelta(seconds=5)
    router, _ = routing(tmp_path, [TARGET], ProviderError("TIMEOUT", "private"),
                        ProviderError("TIMEOUT", "private"), [TARGET])
    router._now_provider = lambda: now
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    assert await lab.bars(A.code, expected=END)
    for _ in range(2):
        now += timedelta(seconds=25)
        await lab.tick()
    with lab.db() as db:
        pause_after_close(db)
        report = evaluate(db)
    await router.aclose()
    assert report["result"] == "VERIFIED"
    assert report["polls"]["tracked"] == report["polls"]["reconciled"] == 2
    assert report["totals"]["cached"] == 0 and report["feed"]["outcomes"]["STALE_FALLBACK"] == 1
    assert "private" not in json.dumps(report)


async def test_only_elapsed_windows_and_verified_feed_can_pass(committed):
    db = committed
    future = END + INTERVAL + timedelta(seconds=4)
    minute_poll.start(db, future)
    with pytest.raises(ValueError):
        capture(db, "14:05", END + INTERVAL - timedelta(microseconds=1))
    current = evaluate(db, "14:05", future)
    assert current["result"] == "PENDING" and not current["closed"]
    assert current["findings"] == [] and current["polls"]["runs"] == 1
    unfinished = evaluate(db)
    assert unfinished["result"] == "INCOMPLETE"
    assert unfinished["polls"]["unfinished"] == 1
    assert {f["code"] for f in unfinished["findings"]} == {"UNVERIFIED_POLL", "UNFINISHED_POLL"}
    db.execute("DELETE FROM paper_minute_poll WHERE started=?", (future.isoformat(),))
    detached = capture(db)
    db.execute("DELETE FROM paper_minute_source_poll")
    result = minute_execution.evaluate(detached)
    assert result["result"] == "VERIFIED" and result["closed"]
    assert result["totals"]["points"] == result["totals"]["archived"] == result["totals"]["due"] == 1
    assert result["totals"]["verified"] == result["totals"]["standby"] == 1
    assert result["feed"]["routeStats"]["primary"]["samples"] == 1
    assert result["feed"]["routeStats"]["standby"]["ok"] == 1
    assert result["coverage"][1]["verifiedFull"] == result["coverage"][1]["polled"] == 1
    window = next(r for r in result["windows"] if r["at"] == "14:05")
    assert window["due"] == window["points"] == window["archived"] == [1]
    assert window["best"] == {"current": 1, "requested": 1}
    assert window["sharedFull"]["verified"] and window["reconciled"] == 1
    assert evaluate(db)["result"] == "INCOMPLETE"


def test_window_gap_needs_matching_sleep_measurement_and_no_future_poll(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    previous, following = END - timedelta(minutes=2), END + timedelta(minutes=7)
    with lab.db() as db:
        for start in (previous, following):
            minute_poll.start(db, start)
        current = evaluate(db, "14:05", END + INTERVAL)["windows"][-1]
        assert current["due"] == [1] and not current["points"] and current["blocked"] is None
        assert current["gap"]["previous"] == previous.isoformat() and "next" not in current["gap"]
        db.execute("INSERT INTO paper_minute_elapsed VALUES(?,?,?)", (following.isoformat(), "unrelated", 340000))
        gap = evaluate(db, "14:10")["windows"][-2]["gap"]
        assert gap["next"] == following.isoformat() and "suspendedMs" not in gap
        db.execute("UPDATE paper_minute_elapsed SET previous=?", (previous.isoformat(),))
        measured = evaluate(db, "14:10")["windows"][-2]["gap"]
        assert measured["suspendedMs"] == 340000


@pytest.mark.parametrize(("change", "result", "code"), [
    ("DELETE FROM paper_minute_account_attempt", "INCOMPLETE", "UNVERIFIED_COMMIT"),
    ("DELETE FROM paper_minute_account_timing", "INCOMPLETE", "UNVERIFIED_COMMIT"),
    ("UPDATE paper_minute_account_timing SET evaluating='2026-12-25T14:06:00+08:00'", "REVIEW", "TIMING_MISMATCH"),
    ("UPDATE paper_decision_input SET payload=x'01'", "INCOMPLETE", "NO_ARCHIVE"),
    ("UPDATE paper_point SET point='{}'", "INCOMPLETE", "UNREADABLE_POINT"),
    ("UPDATE paper_minute_source_poll SET payload='{}'", "INCOMPLETE", "UNVERIFIED_POLL"),
    ("UPDATE paper_minute_source_poll SET payload=json_remove(payload,'$.timings')", "INCOMPLETE", "UNVERIFIED_LATENCY"),
    ("UPDATE paper_minute_source_poll SET payload=json_set(payload,'$.outcomes',1)", "INCOMPLETE", "UNVERIFIED_POLL"),
    ("UPDATE paper_minute_poll SET phase='FAILED'", "REVIEW", "FAILED_POLL"),
    ("UPDATE paper_minute_account_attempt SET finished='2026-12-25T14:10:01+08:00'", "REVIEW", "LATE_FINISH"),
    ("DELETE FROM paper_point", "REVIEW", "LEDGER_MISMATCH"),
])
async def test_no_false_green_on_missing_or_conflicting_evidence(committed, change, result, code):
    committed.execute(change)
    report = evaluate(committed)
    assert report["result"] == result
    assert code in {f["code"] for f in report["findings"]}


async def test_per_book_receipts_are_required_for_python_and_not_confused_with_stale_marks(committed):
    db = committed
    db.execute("UPDATE paper_version SET spec=json_set(spec,'$.rule.kind','python')")
    db.execute("UPDATE paper_point SET point=json_set(point,'$.stale',json_array('600000'))")
    report = evaluate(db)
    assert report["totals"]["archived"] == report["totals"]["cached"] == 0
    assert {f["code"] for f in report["findings"]} == {"MARK_GAP", "NO_ARCHIVE"}
    db.execute("UPDATE paper_point SET point=json_remove(point,'$.stale')")
    db.execute("INSERT INTO paper_minute_close_input SELECT * FROM paper_decision_input")
    assert evaluate(db)["result"] == "VERIFIED"
    raw = json.loads(zlib.decompress(db.execute("SELECT payload FROM paper_minute_close_input").fetchone()[0]))
    raw["sources"][A.code]["quality_status"] = "STALE_FALLBACK"
    db.execute("UPDATE paper_minute_close_input SET payload=?", (zlib.compress(json.dumps(raw).encode()),))
    invalid = evaluate(db)
    assert invalid["result"] == "REVIEW"
    assert invalid["totals"]["cached"] == invalid["totals"]["invalid"] == 1
    assert {f["code"] for f in invalid["findings"]} == {"INVALID_INPUT", "INPUT_MISMATCH"}


def test_missing_entire_session_uses_intervals_not_attempts_or_fixed_ids(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    with lab.db() as db:
        companion(db, lab, END.replace(hour=9, minute=30))
        db.execute("UPDATE paper_account SET book=json_set(book,'$.ridgeAllocation.firstSession','2026-12-28') WHERE id=1")
        report = evaluate(db)
        row, = report["accounts"]
        assert row["id"] == 91 and row["due"] == row["missing"] == 48
        assert report["polls"]["runs"] == 0 and report["feed"] is None
        assert report["result"] == "REVIEW"
        assert all(r["reason"] == "NO_POLL" for r in report["findings"] if r["code"] == "MISSING")
        db.execute("UPDATE paper_account SET book=json_set(book,'$.resumedAt',?) WHERE id=91", (END.isoformat(),))
        assert evaluate(db, "14:05")["result"] == "NO_SAMPLE"
        db.execute("UPDATE paper_version SET spec=json_set(spec,'$.rule.crossCadence','DAILY') WHERE id=91")
        assert evaluate(db)["result"] == "NO_SAMPLE"
        db.execute("UPDATE paper_version SET spec=json_remove(spec,'$.rule.crossCadence') WHERE id=91")
        db.execute("UPDATE paper_account SET lifecycle='PAUSED'")
        db.execute("INSERT INTO paper_run_interval VALUES(91,?,?)", (
            (END - INTERVAL).isoformat(), (END + INTERVAL - timedelta(seconds=1)).isoformat()))
        assert evaluate(db)["result"] == "NO_SAMPLE"


def test_expired_attempts_trace_the_next_point_and_only_precise_prior_orders(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    prior, following = END - INTERVAL, END + INTERVAL
    available = prior + timedelta(seconds=5)
    signal = {"code": A.code, "side": "SELL", "available": available.isoformat(), "action": "信号"}
    fill = dict(signal, action="成交", quantity=100, price=10)
    with lab.db() as db:
        companion(db, lab, prior)
        start = END + timedelta(seconds=4)
        minute_poll.start(db, start)
        minute_poll.account_attempt(db, start, 1, (AccountOutcome.WINDOW_EXPIRED, END), following + timedelta(seconds=2))
        minute_poll.account_attempt(db, start, 91, (AccountOutcome.STRATEGY_ERROR, END), start)
        for version, at, events in [(1, prior, [signal]), (91, following, [fill]),
                                    (1, following, [dict(fill, available=END.isoformat())])]:
            db.execute("INSERT INTO paper_point VALUES(?,?,?)",
                       (version, at.isoformat(), json.dumps({"at": at.isoformat(), "events": events})))
        first = evaluate(db, "14:05")
        assert first["result"] == "REVIEW" and first["deadlines"]["errors"] == 1
        expired, = first["deadlines"]["rows"]
        assert expired["nextAt"] is None
        report = evaluate(db)
        expired, = report["deadlines"]["rows"]
        assert expired["nextAt"] == following.isoformat()
        assert expired["priorOrders"][0]["resolution"] is None
        db.execute("UPDATE paper_point SET point=json_set(point,'$.events[0].available',?) WHERE id=1 AND at=?",
                   (available.isoformat(), following.isoformat()))
        row = evaluate(db)["deadlines"]["rows"][0]
        assert row["priorOrders"][0]["resolution"]["action"] == "成交"
        assert "signals" not in row
