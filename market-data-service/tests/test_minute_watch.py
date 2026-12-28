"""Automatic acceptance must run without an HTTP request and never advance a book itself."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_minute_freshness import A, END, account

from finscope_market_data.paper import lab as module
from finscope_market_data.paper import minute_continuity, minute_execution, minute_poll, minute_watch
from finscope_market_data.paper.engine import SHANGHAI, advance

FRIDAY = "2026-12-25"
MONDAY = "2026-12-28"
PATH = "/v1/paper/versions/desk-studies"
QUERY = {"mode": "minuteExecution", "version": 1}


def at(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=SHANGHAI)


@pytest.fixture
def lab(tmp_path):
    result = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(result, [A])
    return result


def run(lab, now):
    return minute_watch.check(lab, lambda: now)


def read(lab, now, day=None):
    with lab.db() as db:
        db.execute("BEGIN")
        before = db.total_changes
        value = minute_watch.read(db, now, day)
        assert db.total_changes == before
    return value


@pytest.mark.parametrize(("day", "clock", "last", "upcoming"), [
    (FRIDAY, "09:39:59.999999", ("2026-12-24", "15:00"), (FRIDAY, "09:35")),
    (FRIDAY, "09:40", (FRIDAY, "09:35"), (FRIDAY, "09:40")),
    (FRIDAY, "11:34:59", (FRIDAY, "11:25"), (FRIDAY, "11:30")),
    (FRIDAY, "11:35", (FRIDAY, "11:30"), (FRIDAY, "13:05")),
    (FRIDAY, "13:09:59", (FRIDAY, "11:30"), (FRIDAY, "13:05")),
    (FRIDAY, "13:10", (FRIDAY, "13:05"), (FRIDAY, "13:10")),
    (FRIDAY, "15:05", (FRIDAY, "15:00"), (MONDAY, "09:35")),
    ("2026-12-26", "12:05", (FRIDAY, "15:00"), (MONDAY, "09:35")),
    ("2026-10-02", "10:10", ("2026-09-30", "15:00"), ("2026-10-08", "09:35")),
])
def test_schedule_uses_local_trading_deadlines_including_holidays(day, clock, last, upcoming):
    previous, following = minute_watch.schedule(at(day, clock).astimezone(UTC))
    assert previous == minute_watch.Window(*last)
    assert following == minute_watch.Window(*upcoming)


def test_getting_report_can_never_run_or_refresh_an_acceptance(lab, monkeypatch):
    now = at("2026-12-26", "08:30")
    monkeypatch.setattr(module, "stamp", lambda: now)
    app = FastAPI()
    app.include_router(lab.routes())
    with TestClient(app) as client:
        initial = client.post(PATH, json=QUERY).json()
        assert initial["status"] == "NOT_STARTED" and initial["report"] is None
        run(lab, now)
        report = client.post(PATH, json=QUERY).json()
        assert report["status"] == "CURRENT"
        latest, = report["recent"]
        assert latest["day"] == FRIDAY and latest["through"] == "15:00"
        assert latest["origin"] == "HISTORY" and latest["onTime"] == 0
        assert latest["session"] == report["report"]["session"] == "HISTORY"
        assert latest["checks"] == 1 and latest["expected"] == 48
        assert report["report"]["result"] == "REVIEW"
        assert client.post(PATH, json=QUERY).json() == report
        assert client.post(PATH, json={**QUERY, "date": MONDAY}).json()["report"] is None
        assert client.post(PATH, json={**QUERY, "date": "2026-12-33"}).status_code == 422
        assert client.post(PATH, json={**QUERY, "version": 3}).status_code == 422
        now = at(MONDAY, "09:40")
        assert client.post(PATH, json=QUERY).json()["status"] == "DUE"
        now += timedelta(seconds=61)
        delayed = client.post(PATH, json=QUERY).json()
        assert delayed["status"] == "OVERDUE" and delayed["expected"]["through"] == "09:35"
        assert delayed["report"] == report["report"] and delayed["checks"] == report["checks"]


def test_without_one_poll_catches_up_whole_sessions_but_never_fakes_live_checkpoints(lab):
    activated = at("2026-12-26", "10:02")
    run(lab, activated)
    with lab.db() as db:
        before = tuple(db.execute("SELECT * FROM paper_account").fetchone())
    now = at("2026-12-30", "11:37")
    for _ in range(4):
        run(lab, now)
    response = read(lab, now)
    assert [r["day"] for r in response["recent"]] == ["2026-12-30", "2026-12-29", MONDAY, FRIDAY]
    assert [r["origin"] for r in response["recent"]] == ["CATCH_UP"] * 3 + ["HISTORY"]
    assert [r["session"] for r in response["recent"]] == ["RUNNING", "REVIEW", "REVIEW", "HISTORY"]
    assert [r["missing"] for r in response["recent"]] == [24, 48, 48, 12]
    assert all(r["checks"] == 1 and r["onTime"] == 0 for r in response["recent"])
    assert read(lab, now, MONDAY)["report"]["totals"]["missing"] == 48
    assert response["nextAt"] == at("2026-12-30", "13:10").isoformat()
    with lab.db() as db:
        assert tuple(db.execute("SELECT * FROM paper_account").fetchone()) == before
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0


def test_racing_workers_idempotency_and_no_rescanning_a_completed_close(lab, monkeypatch):
    run(lab, at(FRIDAY, "17:17"))
    now = at(MONDAY, "09:40:07")
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: run(lab, now), range(3)))
    report = read(lab, now)
    assert len(report["checks"]) == 1
    assert report["recent"][0]["onTime"] == report["recent"][0]["expected"] == 1
    assert report["report"]["totals"]["missing"] == 1

    def unexpected(*args):
        pytest.fail("checked twice")

    monkeypatch.setattr(minute_execution, "evaluate", unexpected)
    assert run(lab, now + timedelta(seconds=40)) == at(MONDAY, "09:45")
    assert read(lab, now + timedelta(seconds=40))["checks"] == report["checks"]


def test_fault_is_sanitized_saved_and_retried_without_a_failed_pass(lab, monkeypatch, caplog):
    run(lab, at(FRIDAY, "16:04"))
    now = at(MONDAY, "09:40:07")

    def broken(data):
        raise RuntimeError("private message")

    with monkeypatch.context() as m:
        m.setattr(minute_execution, "evaluate", broken)
        assert run(lab, now) == now + minute_watch.RETRY
    failed = read(lab, now)
    assert failed["status"] == "FAILED" and failed["failure"]["day"] == MONDAY
    assert failed["failure"]["type"] == "RuntimeError" and failed["recent"][0]["day"] == FRIDAY
    assert "private message" not in str(failed) + caplog.text
    retry = now + minute_watch.RETRY
    run(lab, retry)
    healthy = read(lab, retry)
    assert healthy["status"] == "CURRENT" and healthy["failure"] is None
    assert healthy["report"]["day"] == MONDAY
    with lab.db() as db:
        db.execute("UPDATE paper_minute_checkpoint SET report=x'01' WHERE day=?", (MONDAY,))
    assert read(lab, retry)["status"] == "UNREADABLE"
    assert read(lab, retry)["report"] is None


@pytest.mark.parametrize(("last", "when", "close", "sleep_ms"), [
    ("13:53:32", "15:14:08", "15:00", 4_800_000),
    ("11:23:32", "11:36:00", "11:30", 0),
])
def test_closing_clock_is_a_reading_not_a_poll_or_a_recovered_decision(lab, monkeypatch, last, when, close, sleep_ms):
    run(lab, at(MONDAY, "09:31"))
    previous, now = at(MONDAY, last), at(MONDAY, when)
    ns = int((now - previous).total_seconds()) * 10**9
    sample = Mock(side_effect=[(300, 200), (300 + ns, 200 + ns - sleep_ms * 10**6)])
    monkeypatch.setattr(minute_continuity, "_sample", sample)
    assert lab.poll_clock.measure(previous) is None
    baseline = lab.poll_clock.previous
    with lab.db() as db:
        minute_poll.start(db, previous)
        minute_poll.stage(db, previous, previous, "COMPLETE")
    run(lab, now)
    state = read(lab, now, MONDAY)
    report = state["report"]
    assert report["through"] == close and report["result"] == "REVIEW"
    assert report["closingClock"] == state["checks"][-1]["closingClock"] == {
        "lastPollAt": previous.isoformat(), "capturedAt": now.isoformat(), "suspendedMs": sleep_ms}
    assert report["windows"][-1]["gap"] == {"at": at(MONDAY, close).isoformat(),
                                           "polls": 0, "previous": previous.isoformat()}
    assert report["polls"]["runs"] == 1 and report["totals"]["missing"] == len(report["windows"])
    assert report["totals"]["points"] == 0 and lab.poll_clock.previous == baseline
    assert read(lab, now, MONDAY) == state
    assert sample.call_count == 2
    if close == "11:30":
        later = at(MONDAY, "13:10")
        run(lab, later)
        afternoon = read(lab, later, MONDAY)
        assert afternoon["checks"][0]["closingClock"] == report["closingClock"]
        assert "closingClock" not in afternoon["report"]
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_poll").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM paper_minute_elapsed").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0


@pytest.mark.parametrize("case", ["restart", "unsupported", "clock_jump", "lunch", "mismatch", "polled", "history"])
def test_closing_clock_requires_same_process_session_and_persisted_poll(lab, monkeypatch, case):
    previous = at(MONDAY, {"lunch": "11:23", "polled": "15:01"}.get(case, "13:53"))
    now = at(MONDAY, "15:14")
    if case != "history":
        run(lab, at(MONDAY, "09:31"))
    ns = int((now - previous).total_seconds()) * 10**9
    sample = Mock(side_effect=[(0, 0), None if case == "unsupported" else
                               (ns + (10**10 if case == "clock_jump" else 0), ns // 2)])
    monkeypatch.setattr(minute_continuity, "_sample", sample)
    if case != "restart":
        lab.poll_clock.measure(previous)
    recorded = previous + timedelta(seconds=1) if case == "mismatch" else previous
    with lab.db() as db:
        minute_poll.start(db, recorded)
        minute_poll.stage(db, recorded, recorded, "COMPLETE")
    run(lab, now)
    state = read(lab, now, MONDAY)
    assert state["status"] == "CURRENT"
    assert "closingClock" not in state["report"] and "closingClock" not in state["checks"][-1]
    if case == "history":
        assert sample.call_count == 1


def test_outstanding_poll_completed_after_close_updates_the_same_checkpoint(lab):
    now = at(FRIDAY, "15:05:01")
    start = at(FRIDAY, "15:03")
    run(lab, at(FRIDAY, "14:50"))
    with lab.db() as db:
        minute_poll.start(db, start)
    run(lab, now)
    before = read(lab, now)
    assert before["report"]["polls"]["unfinished"] == 1
    assert before["checks"][-1]["origin"] == "ON_TIME"
    done = now + timedelta(minutes=2)
    with lab.db() as db:
        minute_poll.account_attempt(db, start, 1, (minute_poll.AccountOutcome.WINDOW_EXPIRED,
                                                   at(FRIDAY, "15:00")), done)
        minute_poll.stage(db, start, done, "COMPLETE")
    run(lab, done)
    after = read(lab, done)
    assert after["report"]["polls"]["unfinished"] == 0
    assert after["report"]["deadlines"]["expired"] == 1
    assert len(after["checks"]) == len(before["checks"])
    assert after["checks"][-1]["origin"] == "ON_TIME" and after["checks"][-1]["checkedAt"] == done.isoformat()
    assert after["checks"][-1]["firstCheckedAt"] == now.isoformat()


async def test_ordinary_run_drives_acceptance_with_no_ui_and_personal_run_does_not(lab, monkeypatch):
    now = at("2026-12-26", "08:30")
    monkeypatch.setattr(module, "stamp", lambda: now)
    monkeypatch.setattr(minute_poll, "guard_trading_hours", AsyncMock())
    for personal in (False, True):
        instance = lab
        if personal:
            instance = module.PaperLab(lab.path.parent / "personal.db", lambda: None)
            instance.source_path = lab.path
        stop = asyncio.Event()
        task = asyncio.create_task(instance.run(stop))
        try:
            async with asyncio.timeout(3):
                if personal:
                    await asyncio.sleep(0)
                    with instance.db() as db:
                        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='paper_minute_watch'").fetchone()
                else:
                    while not read(lab, now)["recent"]:
                        await asyncio.sleep(.01)
                    assert read(lab, now)["report"]["day"] == END.date().isoformat()
        finally:
            stop.set()
            await task


async def simulate_day(lab, monkeypatch, *, interrupted=False):
    from types import SimpleNamespace

    from test_minute_acceptance import companion
    from test_minute_freshness import BACKUP, FRESH, STALE, bar, response

    from finscope_market_data.models import ProviderAttempt

    with lab.db() as db:
        companion(db, lab, END)
    now = at(MONDAY, "09:29")
    monkeypatch.setattr(module, "stamp", lambda: now)
    run(lab, now)

    async def fetch(capability, symbol, **kwargs):
        source = response(symbol, now, quality, [bar(symbol, end=close)])
        source.attempts = [ProviderAttempt(provider_code="TENCENT_MINUTE_PRIMARY", provider_family="TENCENT",
                                           success=quality == FRESH, duration_ms=11,
                                           error_type=None if quality == FRESH else "TIMEOUT")]
        if quality != FRESH:
            source.attempts.append(ProviderAttempt(
                provider_code="TENCENT_MINUTE_STANDBY", provider_family="TENCENT",
                success=quality == BACKUP, duration_ms=38, error_type=None if quality == BACKUP else "TIMEOUT"))
        return source

    lab.router = lambda: SimpleNamespace(fetch=fetch)
    for slot in minute_watch.CLOSES:
        close = at(MONDAY, slot)
        rounds = [BACKUP] if slot == "13:05" else [FRESH]
        if interrupted and slot == "10:40":
            rounds = []
        elif interrupted and slot in ("14:10", "14:15", "14:20"):
            rounds = [STALE] * 12
        elif slot == "09:35":
            rounds.insert(0, STALE)
        for index, quality in enumerate(rounds):
            now = close + timedelta(seconds=6 + 25 * index)
            await lab.tick()
        now = close + timedelta(minutes=5, seconds=2)
        run(lab, now)
    return now, read(lab, now)


async def test_on_time_monitoring_never_clears_missing_books_after_the_feed_recovers(lab, monkeypatch):
    _, data = await simulate_day(lab, monkeypatch, interrupted=True)
    latest = data["recent"][0]
    assert data["status"] == "CURRENT" and latest["onTime"] == latest["checks"] == 48
    assert latest["firstIssue"] == "10:40" and latest["missing"] == 8
    report = data["report"]
    assert latest["session"] == report["session"] == report["result"] == "REVIEW"
    assert report["totals"]["points"] == report["totals"]["archived"] == 88
    assert report["totals"]["cached"] == 0 and report["feed"]["outcomes"]["STALE_FALLBACK"] == 37
    missing = [(row["at"], row["reason"], row["ids"]) for row in report["findings"] if row["code"] == "MISSING"]
    assert missing == [("10:40", "NO_POLL", [1, 91]), ("14:10", "NO_CURRENT", [1, 91]),
                       ("14:15", "NO_CURRENT", [1, 91]), ("14:20", "NO_CURRENT", [1, 91])]
    assert [p["polled"] for p in report["coverage"]] == [23, 24]
    assert [p["verifiedFull"] for p in report["coverage"]] == [23, 21]
    assert all(c["result"] == ("PENDING" if c["through"] < "10:40" else "REVIEW") for c in data["checks"])


async def test_order_history_survives_outages_lunch_and_recovery_without_backdating(lab, monkeypatch):
    goals = {"10:30": .3, "11:25": .3, "11:30": .3, "13:05": .3,
             "14:00": .65, "14:55": .65, "15:00": .65}

    async def forward(book, rule, spec, history, end, seen, decision_clock):
        def decide(*args):
            weight = goals.get(end.strftime("%H:%M"))
            return ({A.code: weight}, {A.code: 1}) if weight else ({}, {})

        return advance(book, None, history, end, seen, spec.capital, universe=spec.codes,
                       decide=decide, decision_clock=decision_clock)

    monkeypatch.setattr(lab, "forward", forward)
    now, data = await simulate_day(lab, monkeypatch, interrupted=True)
    orders = data["report"]["orders"]
    assert orders["issued"] == 6 and orders["blocked"] == 8
    assert orders["outcomes"] == {"FILLED": 2, "EXPIRED": 4}
    assert orders["issues"] == {"ORDER_GAP": 4}
    assert [b["at"] for b in orders["blocks"] if b["id"] == 1] == ["11:25", "11:30", "14:55", "15:00"]
    for version in (1, 91):
        morning, filled, afternoon = [r for r in orders["rows"] if r["id"] == version]
        assert morning["windows"] == [{"at": "10:40", "state": "MISSING", "reason": "NO_POLL"}]
        assert morning["nextAt"] == morning["resultAt"] == "10:45"
        assert filled["at"] == "13:05" and filled["outcome"] == "FILLED" and filled["resultAt"] == "13:15"
        assert afternoon["windows"] == [{"at": "14:10", "state": "MISSING", "reason": "NO_CURRENT"}]
        assert afternoon["nextAt"] == afternoon["resultAt"] == "14:25"
    # Reopen each cumulative checkpoint after the close. Later results may only appear in later checks.
    waiting = read(lab, at(MONDAY, "10:40:03"))["report"]["orders"]
    missed = read(lab, at(MONDAY, "10:45:03"))["report"]["orders"]
    resumed = read(lab, at(MONDAY, "10:50:03"))["report"]["orders"]
    assert waiting["outcomes"] == {"WAITING": 2} and not waiting["issues"]
    assert missed["outcomes"] == {"NO_RESULT": 2} and missed["issues"] == {"ORDER_GAP": 2}
    assert all(not r.get("nextAt") and "resultAt" not in r for r in missed["rows"])
    assert resumed["outcomes"] == {"EXPIRED": 2}
    app = FastAPI()
    app.include_router(lab.routes())
    query = dict(QUERY, date=MONDAY, checkThrough="10:40")
    with TestClient(app) as client:
        selected = client.post(PATH, json=query).json()
        assert selected["report"]["orders"] == missed
        assert selected["report"]["through"] == selected["checks"][-1]["through"] == "10:40"
        assert selected["report"]["session"] == "RUNNING"
        assert selected["expected"]["through"] == selected["recent"][0]["through"] == "15:00"
        assert selected["asOf"] == now.isoformat() and selected["status"] == "CURRENT"
        assert client.post(PATH, json=QUERY).json()["report"]["orders"] == orders
        with lab.db() as db:
            db.execute("DELETE FROM paper_minute_checkpoint WHERE day=? AND through='10:40'", (MONDAY,))
        missing = client.post(PATH, json=query).json()
        assert missing["report"] is None and not missing["checks"]
        assert missing["recent"][0]["checks"] == 47


def test_fixed_check_requires_an_explicit_saved_day_and_valid_close(lab, monkeypatch):
    now = at("2026-12-30", "08:30")
    run(lab, now)
    monkeypatch.setattr(module, "stamp", lambda: now)
    app = FastAPI()
    app.include_router(lab.routes())
    with TestClient(app) as client:
        query = dict(QUERY, date=FRIDAY, checkThrough="10:40")
        for invalid in ({"date": None}, {"mode": "minuteSources"}, {"checkThrough": "11:35"},
                        {"checkThrough": "09:39"}, {"checkThrough": "9:35"}, {"checkThrough": ""}):
            assert client.post(PATH, json={**query, **invalid}).status_code == 422
        for day in (FRIDAY, MONDAY, "2026-12-31"):
            missing = client.post(PATH, json={**query, "date": day}).json()
            assert missing["report"] is None and not missing["checks"]
        assert client.post(PATH, json={**QUERY, "date": FRIDAY}).json()["report"]["reconstructed"]


async def test_real_poll_to_checkpoint_path_through_two_simulated_sessions(lab, monkeypatch):
    now, data = await simulate_day(lab, monkeypatch)
    assert data["status"] == "CURRENT"
    assert data["recent"][0]["onTime"] == data["recent"][0]["checks"] == 48
    assert all(c["result"] == "PENDING" for c in data["checks"][:-1])
    report = data["report"]
    assert report["result"] == "VERIFIED" and report["findings"] == []
    assert report["session"] == data["recent"][0]["session"] == "VERIFIED"
    assert report["polls"]["runs"] == report["polls"]["reconciled"] == 49
    assert report["feed"]["routeStats"]["standby"]["p95Ms"] == 38
    assert report["feed"]["outcomes"]["STALE_FALLBACK"] == 1
    assert report["totals"]["cached"] == 0 and report["totals"]["standby"] == 2
    assert report["totals"]["due"] == report["totals"]["points"] == report["totals"]["archived"] == 96
    assert report["deadlines"]["committed"] == 96
    assert [p["verifiedFull"] for p in report["coverage"]] == [24, 24]
    with lab.db() as db:
        db.execute("DELETE FROM paper_minute_checkpoint WHERE day=? AND through='09:35'", (MONDAY,))
    result = read(lab, now)
    assert result["report"]["result"] == "VERIFIED"
    assert result["report"]["session"] == result["recent"][0]["session"] == "CHECK_GAP"


def test_whole_day_gate_does_not_promote_partial_or_historical_samples():
    last = dict(origin="ON_TIME", through="15:00", result="VERIFIED", dueWindows=47)
    assert minute_watch._session(last, 48) == "COVERAGE_GAP"
    assert minute_watch._session(dict(last, origin="HISTORY"), 48) == "HISTORY"
    assert minute_watch._session(dict(last, result="NO_SAMPLE"), 48) == "NO_SAMPLE"
    assert minute_watch._session(dict(last, result="INCOMPLETE"), 48) == "INCOMPLETE"
