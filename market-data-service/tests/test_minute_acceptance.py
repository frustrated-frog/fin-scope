"""Decision-day acceptance uses the active intervals and each book's actual windows."""
import json
import zlib
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_closed_minute_routes import PREVIOUS, TARGET, routing
from test_minute_freshness import END, FRESH, STALE, A, B, account, bar, response

from finscope_market_data.models import ProviderAttempt
from finscope_market_data.paper import decision_inputs, minute_poll, minute_review
from finscope_market_data.paper import lab as module
from finscope_market_data.paper.engine import INTERVAL
from finscope_market_data.paper.existing_strategy_forward import MOMENTUM_KEY

DAY = END.date().isoformat()
AFTER = END.replace(hour=15, minute=5)


def report(db, now=AFTER):
    before = db.total_changes
    result = minute_review.source_history(db, DAY, now, MOMENTUM_KEY)
    assert db.total_changes == before
    audit = result["audit"]
    return audit["acceptance"], next(s for s in audit["slots"] if s["at"] == "14:05")


def pause_after_close(db):
    db.execute("INSERT INTO paper_run_interval SELECT id,started,? FROM paper_account", ((END + INTERVAL).isoformat(),))
    db.execute("UPDATE paper_account SET lifecycle='PAUSED'")


def companion(db, lab, started):
    db.execute("INSERT INTO paper_version SELECT 91,?,spec,history,created FROM paper_version WHERE id=1", (MOMENTUM_KEY,))
    lab.open_account(db, 91, lab.spec(db, 91), started=started.isoformat())


def test_overlapping_poll_does_not_hide_an_expired_decision_on_another_clock(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    first = END + timedelta(seconds=10)
    busy = first + timedelta(seconds=25)
    with lab.db() as db:
        companion(db, lab, END - INTERVAL)
        for start in (first, busy):
            minute_poll.start(db, start)
            minute_poll.stage(db, start, start, "EVALUATING", requested=1, received=1, current_quotes=1)
        outcome = minute_poll.AccountOutcome
        minute_poll.account_attempt(db, first, 1, (outcome.WINDOW_EXPIRED, END), END + INTERVAL + timedelta(seconds=1))
        minute_poll.account_attempt(db, busy, 1, (outcome.IN_PROGRESS, None), busy)
        minute_poll.account_attempt(db, first, 91, (outcome.WAITING_FOR_QUOTES, END), first)
        minute_poll.account_attempt(db, busy, 91, (outcome.STRATEGY_ERROR, END), busy)
        _, slot = report(db)
        assert [(c["id"], c["gap"]) for c in slot["checks"]] == [(1, "WINDOW_EXPIRED"), (91, "STRATEGY_ERROR")]
        assert [r["account"] for r in slot["rounds"]] == ["WINDOW_EXPIRED", "IN_PROGRESS"]


async def test_independent_registration_and_precise_deadlines_through_http(tmp_path, monkeypatch):
    now = END + timedelta(seconds=3)
    router, _ = routing(tmp_path, [PREVIOUS], [PREVIOUS], [PREVIOUS], [TARGET])
    router._now_provider = lambda: now
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    with lab.db() as db:
        companion(db, lab, END)
    await lab.tick()
    with lab.db() as db:
        check, slot = report(db, END + INTERVAL - timedelta(microseconds=1))
        assert check["result"] == "PENDING"
        assert [c["state"] for c in slot["checks"]] == ["PENDING", "INACTIVE"]
        assert check["accounts"][0]["due"] == check["accounts"][0]["missing"] == 0
        check, slot = report(db, END + INTERVAL)
        assert check["result"] == "REVIEW"
        assert slot["checks"][0]["gap"] == "NO_CURRENT"
        assert check["accounts"][0]["missing"] == 1
    now = END + timedelta(seconds=35)
    await lab.tick()
    with lab.db() as db:
        pause_after_close(db)
        assert report(db, now)[0]["result"] == "PENDING"
    now = AFTER
    app = FastAPI()
    app.include_router(lab.routes())
    with TestClient(app) as client:
        reply = client.post("/v1/paper/versions/desk-studies", json={"mode": "minuteSources", "version": 1})
        assert reply.status_code == 200
        audit = reply.json()["audit"]
    check = audit["acceptance"]
    assert check["result"] == "VERIFIED" and check["closed"] and check["reconciled"] == 2
    original, other = check["accounts"]
    assert original["id"] == original["due"] == original["points"] == original["verified"] == original["standby"] == 1
    assert other["id"] == 91 and other["points"] == other["due"] == other["missing"] == 0
    slot = next(s for s in audit["slots"] if s["at"] == "14:05")
    assert slot["sharedFull"] == {"at": slot["checks"][0]["firstFullAt"], "count": 1, "verified": True}
    assert slot["checks"][0]["firstFullAt"] == (END + timedelta(seconds=35)).isoformat()
    assert slot["checks"][1]["state"] == "INACTIVE"
    await router.aclose()


def test_fully_missing_sessions_exclude_weekend_lunch_and_paused_intervals(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    first = END.replace(day=23, hour=9, minute=34)
    with lab.db() as db:
        db.execute("UPDATE paper_account SET started=?,book=json_set(book,'$.resumedAt',?)",
                   (first.isoformat(), END.replace(hour=11, minute=28).isoformat()))
        db.execute("INSERT INTO paper_run_interval VALUES(1,?,?)", (first.isoformat(), AFTER.replace(day=23).isoformat()))
        audit = minute_review.source_history(db, None, AFTER + timedelta(days=2), MOMENTUM_KEY)
        assert audit["days"] == [DAY, "2026-12-23"]
        assert audit["audit"]["polls"]["runs"] == 0
        row = audit["audit"]["acceptance"]["accounts"][0]
        assert row["due"] == row["missing"] == 25 and row["points"] == 0
        assert audit["audit"]["slots"][23]["checks"][0]["gap"] == "NO_POLL"
        closed = minute_review.source_history(db, "2026-12-23", AFTER, MOMENTUM_KEY)["audit"]
        assert closed["acceptance"]["accounts"][0]["missing"] == 48
        assert closed["acceptance"]["result"] == "REVIEW"
        assert minute_review.source_history(db, None, first + timedelta(minutes=5), MOMENTUM_KEY)["audit"] is None


def point(db, version, payload=None):
    db.execute("INSERT INTO paper_point VALUES(?,?,?)",
               (version, END.isoformat(), json.dumps({"at": END.isoformat(), "equity": 10000, "events": []})))
    if payload is not None:
        db.execute("INSERT INTO paper_decision_input VALUES(?,?,?)", (version, END.isoformat(), payload))


@pytest.mark.parametrize("damage", ["compressed", "ready", "seen", "shape", "empty", "price", "boolean", "time"])
def test_daily_review_isolates_bad_inputs_but_keeps_the_point_and_neighbors(tmp_path, damage):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    seen = END + timedelta(seconds=8)
    raw = decision_inputs.encode({A.code: [bar()]}, [A.code], seen, seen,
                                 sources={A.code: {"quality_status": FRESH, "retrieved_at": seen.isoformat()}})
    body = json.loads(zlib.decompress(raw))
    values = body["windows"][A.code]
    if damage in ("ready", "seen"):
        del body[damage]
    elif damage == "shape":
        values[0].pop()
    elif damage == "empty":
        values.clear()
    elif damage == "price":
        values[0][2] = 0
    elif damage == "boolean":
        values[0][5] = True
    elif damage == "time":
        values[0][0] = END.replace(tzinfo=None).isoformat()
    payload = b"broken" if damage == "compressed" else zlib.compress(json.dumps(body).encode())
    with lab.db() as db:
        point(db, 1, payload)
        later = END + INTERVAL
        valid = decision_inputs.encode({A.code: [bar(end=later)]}, [A.code], later, later)
        for at, data in [(later, valid), (END + timedelta(days=3), b"broken")]:
            db.execute("INSERT INTO paper_point VALUES(1,?,?)",
                       (at.isoformat(), json.dumps({"at": at.isoformat(), "equity": 10000, "events": []})))
            db.execute("INSERT INTO paper_decision_input VALUES(1,?,?)", (at.isoformat(), data))
        before = db.total_changes
        audit = minute_review.review(db, DAY, as_of=AFTER)
        assert audit["snapshots"] == audit["incomplete"] == audit["incompleteNext"] == 1
        assert audit["quoteVersions"]["bars"] == 1
        assert next(s for s in audit["slots"] if s["at"] == "14:05")["decision"] is not None
        assert "14:05" not in {s["at"] for s in audit["missing"]}
        check, slot = report(db)
        assert check["result"] != "VERIFIED"
        if damage in ("shape", "price", "boolean"):
            assert slot["checks"][0]["reasons"] == {"INVALID_WINDOW": 1}
            assert slot["checks"][0]["verified"] == 0
        assert db.total_changes == before


@pytest.mark.parametrize("payload", [None, b"broken", zlib.compress(b"{}")])
def test_unreadable_archive_is_distinct_from_missing_point_and_other_account(tmp_path, payload):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    with lab.db() as db:
        companion(db, lab, END - INTERVAL)
        pause_after_close(db)
        point(db, 91, payload)
        check, slot = report(db)
        assert slot["decision"] is None
        assert [c["state"] for c in slot["checks"]] == ["MISSING", "NO_ARCHIVE"]
        assert check["accounts"][1]["points"] == 1 and not check["accounts"][1]["archived"]
        assert check["result"] == "REVIEW"
        point(db, 1)
        check, slot = report(db)
        assert check["result"] == "INCOMPLETE"
        assert slot["decision"]["inputs"] is None


@pytest.mark.parametrize(("age", "quality", "shift", "reason"), [
    (3, FRESH, 0, None), (300, FRESH, 0, None), (2, FRESH, 0, "OUTSIDE_WINDOW"),
    (301, FRESH, 0, "OUTSIDE_WINDOW"), (4, STALE, 0, "STALE_FALLBACK"), (4, FRESH, -1, "LATE_BAR"),
    (4, FRESH, 1, "LATE_BAR"), (4, None, 0, "UNVERIFIED_SOURCE"), (None, FRESH, 0, "MISSING_TIME"),
])
def test_archive_rechecks_quality_bar_and_receipt_in_exchange_time(tmp_path, age, quality, shift, reason):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    seen = END + INTERVAL
    received = (END + timedelta(seconds=age)).astimezone(UTC).isoformat() if age else "2026-12-25T14:05:12"
    raw = decision_inputs.encode({A.code: [bar(end=END + shift * INTERVAL)]}, [A.code], seen, seen,
                                 sources={A.code: {"quality_status": quality, "retrieved_at": received}})
    with lab.db() as db:
        pause_after_close(db)
        point(db, 1, raw)
        check, slot = report(db)
        row = check["accounts"][0]
        assert slot["checks"][0]["reasons"] == ({reason: 1} if reason else {})
        assert not slot["checks"][0]["late"] and row["verified"] == int(not reason)
        assert row["invalid"] + row["unverified"] + row["verified"] == row["used"] == 1
        assert row["unverified"] == int(reason in ("UNVERIFIED_SOURCE", "MISSING_TIME"))
        assert check["result"] == ("REVIEW" if row["invalid"] else "INCOMPLETE")


def test_partial_decision_and_late_shared_coverage_do_not_prove_recovery_for_the_book(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A, B])
    now = END + timedelta(seconds=132)
    fields = {A.code: {"quality_status": FRESH, "retrieved_at": now.isoformat()}, B.code: {"quality_status": STALE}}
    with lab.db() as db:
        pause_after_close(db)
        point(db, 1, decision_inputs.encode({A.code: [bar()]}, [A.code, B.code], now, now, sources=fields))
        for seconds, current in [(130, 1), (200, 2), (250, 2)]:
            started = END + timedelta(seconds=seconds)
            minute_poll.start(db, started)
            at = END + timedelta(seconds=310 if seconds == 200 else seconds + 1)
            minute_poll.stage(db, started, at, "EVALUATING", requested=2, received=2, current_quotes=current)
            if current == 1:
                minute_poll.account_attempt(db, started, 1, ("COMMITTED", END), now + timedelta(seconds=1))
        check, slot = report(db)
        row = check["accounts"][0]
        assert row["early"] == row["partial"] == row["unusedCached"] == row["verified"] == 1
        assert not row["invalid"] and not row["cached"] and not row["recovered"]
        assert slot["checks"][0]["firstFullAt"] is None
        assert slot["sharedFull"] == {"at": (END + timedelta(seconds=251)).isoformat(), "count": 2, "verified": False}


def test_late_strategy_and_after_seen_receipt_are_separate_from_freshness_and_missing_evidence(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A, B])
    seen = END + timedelta(seconds=12)
    ready = END + INTERVAL + timedelta(microseconds=1)
    data = {A.code: {"quality_status": FRESH, "retrieved_at": (seen + timedelta(milliseconds=1)).isoformat()},
            B.code: {"quality_status": FRESH, "retrieved_at": seen.isoformat()}}
    raw = decision_inputs.encode({A.code: [bar()], B.code: [bar(B), bar(B)]}, [A.code, B.code], seen, ready, sources=data)
    with lab.db() as db:
        pause_after_close(db)
        point(db, 1, raw)
        check, slot = report(db)
        assert check["accounts"][0]["late"] == 1
        assert slot["checks"][0]["reasons"] == {"AFTER_SEEN": 1, "DUPLICATE_BAR": 1}
        assert slot["checks"][0]["invalid"] == 2 and not slot["checks"][0]["unverified"]


async def test_fully_covered_book_can_commit_before_shared_poll_ends_and_incomplete_evidence_cannot_pass(tmp_path, monkeypatch):
    now = END + timedelta(seconds=35)
    router, _ = routing(tmp_path, [TARGET])
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        pause_after_close(db)
        later = (now + timedelta(seconds=18)).isoformat()
        db.execute("UPDATE paper_minute_poll_stage SET at=? WHERE phase='EVALUATING'", (later,))
        status, slot = report(db)
        assert status["result"] == "VERIFIED" and slot["sharedFull"]["at"] == later
        row = slot["checks"][0]
        assert row["finishedAt"] == row["firstFullAt"] == now.isoformat() and not row["early"]
        db.execute("UPDATE paper_minute_source_poll SET payload=json_remove(payload,'$.passed')")
        status, slot = report(db)
        assert not status["reconciled"] and not slot["sharedFull"]["verified"]
        assert status["result"] == "INCOMPLETE" and status["accounts"][0]["verified"] == 1
        db.execute("DELETE FROM paper_minute_source_poll")
        assert report(db)[0]["result"] == "INCOMPLETE"
    await router.aclose()


@pytest.mark.parametrize("reason", ["settled", "point", "book", "portfolio", "next", "receipt", "new"])
async def test_only_skip_fully_covered_and_posted_slots(tmp_path, monkeypatch, reason):
    now = END + timedelta(seconds=35)
    router, _ = routing(tmp_path, [TARGET])
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 1
        if reason == "point":
            db.execute("DELETE FROM paper_point")
        elif reason == "book":
            db.execute("UPDATE paper_account SET book=json_set(book,'$.last',NULL)")
        elif reason == "portfolio":
            db.execute("INSERT INTO portfolio_account(id,state,lifecycle,started,status) VALUES(1,'{}','RUNNING','now','')")
        elif reason == "receipt":
            db.execute("UPDATE paper_minute_source_poll SET payload=json_remove(payload,'$.passed')")
        elif reason == "new":
            companion(db, lab, now)
    now += INTERVAL if reason == "next" else timedelta(seconds=25)
    started = []
    monkeypatch.setattr(lab.poll_clock, "measure", lambda at: started.append(at))
    requests = []

    async def fetch(code, *, expected):
        requests.append((code, expected))
        return []

    monkeypatch.setattr(lab, "bars", fetch)
    await lab.tick()
    skip = reason == "settled"
    assert started == ([] if skip else [now])
    assert requests == ([] if skip else [(A.code, END + INTERVAL if reason == "next" else END)])
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_poll").fetchone()[0] == (1 if skip else 2)
    await router.aclose()


async def test_account_recovery_requires_actual_codes_and_a_later_poll_not_equal_batch_size(tmp_path, monkeypatch):
    now = END + decision_inputs.RECOVERY_WAIT

    async def fetch(capability, symbol, **kwargs):
        stale = symbol == B and now == END + decision_inputs.RECOVERY_WAIT
        result = response(symbol, now, STALE if stale else FRESH, [bar(symbol)])
        result.attempts = [ProviderAttempt(provider_code="TENCENT_MINUTE_PRIMARY", provider_family="TENCENT",
                                           success=not stale, duration_ms=11, error_type="TIMEOUT" if stale else None)]
        return result

    lab = module.PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A, B])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    now += timedelta(seconds=25)
    await lab.tick()
    with lab.db() as db:
        pause_after_close(db)
        check, slot = report(db)
        assert check["accounts"][0]["recovered"] == 1 and check["reconciled"] == 2
        record = slot["checks"][0]
        assert record["partial"] and not record["early"] and not record["invalid"] and not record["mismatch"]
        assert record["firstFullAt"] == now.isoformat() and record["finishedAt"] < now.isoformat()
        assert check["result"] == "REVIEW"
        db.execute("""UPDATE paper_minute_source_poll SET payload=json_set(payload,'$.passed.FRESH_PRIMARY[1]','600022')
                      WHERE started=?""", (now.isoformat(),))
        check, slot = report(db)
        assert not check["accounts"][0]["recovered"] and slot["checks"][0]["firstFullAt"] is None
        assert slot["sharedFull"]["verified"]
        db.execute("""UPDATE paper_minute_source_poll SET payload=json_set(payload,'$.passed.FRESH_PRIMARY[0]','600022')
                      WHERE started=?""", (record["started"],))
        assert report(db)[0]["accounts"][0]["mismatch"] == 1
