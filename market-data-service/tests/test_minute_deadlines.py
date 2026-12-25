"""A late finish is not proof that a strategy published its signals late."""
import json
from datetime import UTC, timedelta

import pytest
from test_minute_acceptance import AFTER, DAY, END
from test_minute_ledger import SEEN, order, point

from finscope_market_data.paper import minute_deadlines, minute_poll, minute_review
from finscope_market_data.paper.engine import INTERVAL
from finscope_market_data.paper.lab import PaperLab

DEADLINE = END + INTERVAL
LATE = DEADLINE + timedelta(milliseconds=1)
DONE = LATE + timedelta(seconds=2)
RESOLVED = END + 3 * INTERVAL


def attempt(db, version, finish, outcome="COMMITTED", *, at=END):
    minute_poll.account_attempt(db, SEEN, version, (outcome, at), finish)


def record(db, version, at, *events):
    db.execute("INSERT INTO paper_point VALUES(?,?,?)", (version, at.isoformat(), json.dumps(point(at, *events))))


def test_finish_and_release_times_are_separate_across_books_and_exclude_retries(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    available = LATE.astimezone(UTC).isoformat()
    signal = order("信号", available=available, privateNote="not part of the report")
    with lab.db() as db:
        minute_poll.start(db, SEEN)
        attempt(db, 1, DEADLINE)
        attempt(db, 3, DONE)
        attempt(db, 4, DONE)
        attempt(db, 5, DONE, "WINDOW_EXPIRED")
        attempt(db, 6, DONE, "ALREADY_PROCESSED")
        attempt(db, 7, DONE, "IN_PROGRESS")
        record(db, 3, END, signal, order("信号", available=DEADLINE.isoformat()),
               order("信号", available=None), order("信号", available=AFTER.isoformat()))
        record(db, 4, END, order("信号"))
        record(db, 3, RESOLVED, order("未成交", available=LATE.isoformat(), reason="委托过期"))
        record(db, 4, RESOLVED, order("成交", available=available, price=10, quantity=100))
        before = db.total_changes
        assert minute_deadlines.review(db, DAY, DEADLINE)["rows"] == []
        assert "resolution" not in minute_deadlines.review(db, DAY, DONE)["rows"][0]["signals"][0]
        audit = minute_review.review(db, DAY, as_of=AFTER, sources_only=True)
        report = audit["deadlines"]
        assert db.total_changes == before
    assert report["accounts"] == 4 and report["committed"] == 3
    assert report["late"] == 2 and report["expired"] == 1 and report["unverified"] == 0
    late, no_late_signal, expired = report["rows"]
    assert late["at"] == "14:05" and late["id"] == 3 and late["overtimeMs"] == 2001
    assert late["unverifiedSignals"] == 2 and len(late["signals"]) == 1
    result = late["signals"][0]
    assert result["availableAt"] == LATE.isoformat() and "privateNote" not in result
    assert result["resolution"]["reason"] == "委托过期"
    assert no_late_signal["signals"] == [] and no_late_signal["unverifiedSignals"] == 0
    assert expired["outcome"] == "WINDOW_EXPIRED" and "signals" not in expired


@pytest.mark.parametrize("broken", [
    None, "bad", '{"events":"[bad"}', '{"events":[{}]}', '{"events":[{"action":"信号","code":"600000"}]}',
])
def test_missing_or_malformed_ledger_cannot_count_as_no_late_signals(tmp_path, broken):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        attempt(db, 3, LATE)
        if broken:
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (3, END.isoformat(), broken))
        row, = minute_deadlines.review(db, DAY, AFTER)["rows"]
        assert row["overtimeMs"] == 1 and "signals" not in row


def test_invalid_attempt_clocks_are_reported_separately_from_timed_commits(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        for i, observed in enumerate((None, END.replace(tzinfo=None), END - timedelta(days=1),
                                      END + timedelta(seconds=1), END.replace(minute=3), DEADLINE)):
            attempt(db, i + 1, DONE, at=observed)
        attempt(db, 9, END)
        assert minute_deadlines.review(db, DAY, AFTER) == {
            "accounts": 7, "unverified": 7, "committed": 0, "late": 0, "expired": 0, "rows": [],
        }
