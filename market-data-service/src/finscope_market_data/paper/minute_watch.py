"""Persistent acceptance checkpoints driven by the ordinary five-minute worker, never by a page read."""
import asyncio
import json
import logging
import sqlite3
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from ..forecast.trading_calendar import next_session, previous_session, verified_through
from ..overnight.engine import expected_times
from . import minute_evidence, minute_execution, minute_orders, minute_poll
from .engine import INTERVAL, SHANGHAI
from .minute_acceptance import Result

log = logging.getLogger(__name__)
CLOSES = tuple(expected_times("15:00"))
ON_TIME = timedelta(minutes=1)
RETRY = timedelta(seconds=25)
SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_minute_watch (
    id INTEGER PRIMARY KEY CHECK(id=1), activated TEXT NOT NULL,
    failed_at TEXT, failed_day TEXT, failed_through TEXT, failure TEXT);
CREATE TABLE IF NOT EXISTS paper_minute_checkpoint (
    day TEXT NOT NULL, through TEXT NOT NULL, first_checked TEXT NOT NULL, captured TEXT NOT NULL, checked TEXT NOT NULL,
    origin TEXT NOT NULL, result TEXT NOT NULL, revision TEXT, summary TEXT NOT NULL, report BLOB NOT NULL,
    PRIMARY KEY(day,through));
"""


class Origin(StrEnum):
    HISTORY = "HISTORY"
    CATCH_UP = "CATCH_UP"
    ON_TIME = "ON_TIME"


@dataclass(frozen=True, order=True)
class Window:
    day: str
    through: str

    @property
    def due(self):
        return datetime.fromisoformat(f"{self.day}T{self.through}").replace(tzinfo=SHANGHAI) + INTERVAL


def schedule(now):
    """Return the latest fully elapsed decision and the next deadline, including the lunch break."""
    local = now.astimezone(SHANGHAI)
    today = local.date()
    if today.year > verified_through():
        return None, None
    last = upcoming = None
    if minute_poll.trading_date(today):
        for at in CLOSES:
            window = Window(str(today), at)
            if window.due > local:
                upcoming = window
                break
            last = window
    if last is None and (prior := previous_session(today)):
        last = Window(str(prior), CLOSES[-1])
    if upcoming is None and (following := next_session(today)):
        upcoming = Window(str(following), CLOSES[0])
    return last, upcoming


def _targets(activated, latest):
    # One cumulative report suffices for a missed session. Never invent the intermediate checkpoints.
    first = schedule(activated)[0]
    day = date.fromisoformat(first.day) if first else next_session(activated.date() - timedelta(days=1))
    yield latest
    while day and day.isoformat() < latest.day:
        yield Window(day.isoformat(), CLOSES[-1])
        day = next_session(day)


def _revision(db, target):
    """A task still in flight at the deadline may finish during lunch or after the close."""
    until = target.day + "Z" if target.through == CLOSES[-1] else target.due.isoformat()
    bounds = (target.day, until)
    polls = db.execute("""SELECT count(*),max(updated),sum(phase IN ('COMPLETE','FAILED'))
                        FROM paper_minute_poll WHERE started>=? AND started<?""", bounds).fetchone()
    attempts = db.execute("""SELECT count(*),max(finished) FROM paper_minute_account_attempt
                           WHERE started>=? AND started<?""", bounds).fetchone()
    return json.dumps([*polls, *attempts])


def _origin(target, activated, checked):
    if target.due <= activated:
        return Origin.HISTORY
    if activated >= target.due - INTERVAL or checked > target.due + ON_TIME:
        return Origin.CATCH_UP
    return Origin.ON_TIME


def _summary(report):
    totals = report["totals"]
    return {"accounts": len(report["accounts"]), "due": totals["due"], "missing": totals["missing"],
            "dueWindows": sum(bool(w["due"]) for w in report["windows"]),
            "cached": totals["cached"], "archived": totals["archived"], "points": totals["points"],
            "partial": totals["partial"], "expired": report["deadlines"]["expired"],
            "late": report["deadlines"]["late"], "reconciled": report["polls"]["reconciled"],
            **({"closingClock": report["closingClock"]} if "closingClock" in report else {}),
            "polls": report["polls"]["runs"], "firstIssue": next(
                (r["at"] for r in report["findings"] if r["at"] and not r["incomplete"]), None)}


def _save(lab, target, activated, captured, checked, report, revision):
    origin = _origin(target, activated, checked)
    summary = json.dumps(_summary(report), separators=(",", ":"))
    payload = zlib.compress(json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(), 1)
    with lab.db() as db:
        db.execute("""
            INSERT INTO paper_minute_checkpoint VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(day,through) DO UPDATE SET
                captured=excluded.captured,checked=excluded.checked,result=excluded.result,
                revision=excluded.revision,summary=excluded.summary,report=excluded.report
            WHERE paper_minute_checkpoint.captured<excluded.captured
              AND paper_minute_checkpoint.revision IS NOT NULL
            """, (target.day, target.through, checked.isoformat(), captured.isoformat(), checked.isoformat(), origin,
                  report["result"], revision if report["polls"]["unfinished"] else None, summary, payload))
        db.execute("""UPDATE paper_minute_watch SET failed_at=NULL,failed_day=NULL,failed_through=NULL,failure=NULL
            WHERE failed_day=? AND failed_through<=? AND failed_at<=?""",
                   (target.day, target.through, captured.isoformat()))


def _failed(lab, target, now, error):
    # Persist only a class name, never URLs, strategy payloads or raw provider messages.
    log.warning("minute acceptance failed for %s %s: %s", target.day, target.through, type(error).__name__)
    try:
        with lab.db() as db:
            db.execute("""UPDATE paper_minute_watch SET failed_at=?,failed_day=?,failed_through=?,failure=?
                       WHERE id=1 AND (failed_at IS NULL OR failed_at<=?)""",
                       (now.isoformat(), target.day, target.through, type(error).__name__, now.isoformat()))
    except sqlite3.Error:
        log.warning("minute acceptance status temporarily unavailable")


def check(lab, clock):
    """Process at most one snapshot per call. A catch-up queue never blocks market data workers."""
    now = clock().astimezone(SHANGHAI)
    latest, upcoming = schedule(now)
    next_check = upcoming.due if upcoming else now + timedelta(minutes=5)
    if hasattr(lab, "source_path"):
        return next_check
    with lab.db() as db:
        row = db.execute("SELECT activated FROM paper_minute_watch WHERE id=1").fetchone()
        if not row:
            db.execute("INSERT OR IGNORE INTO paper_minute_watch(id,activated) VALUES(1,?)", (now.isoformat(),))
            row = db.execute("SELECT activated FROM paper_minute_watch WHERE id=1").fetchone()
        activated = datetime.fromisoformat(row[0]).astimezone(SHANGHAI)
        if latest is None:
            return next_check
        completed = {(day, through): revision for day, through, revision in db.execute("""
            SELECT day,through,revision FROM paper_minute_checkpoint
            WHERE through='15:00' OR day=?""", (latest.day,))}
        target = None
        for window in _targets(activated, latest):
            if (window.day, window.through) not in completed:
                target = window
                break
            revision = completed[window.day, window.through]
            if revision is not None and window == latest:
                delay = RETRY if now < window.due + INTERVAL else INTERVAL
                next_check = min(next_check, now + delay)
                if revision != _revision(db, window):
                    target = window
                    break
    if target is None:
        return next_check
    try:
        with lab.db() as db:
            db.execute("BEGIN")
            # Acquire the snapshot before sampling its clock. A poll may have just committed.
            db.execute("SELECT activated FROM paper_minute_watch WHERE id=1").fetchone()
            captured = clock().astimezone(SHANGHAI)
            elapsed = None
            if (target.through in ("11:30", "15:00") and target.day == captured.date().isoformat()
                    and target.due > activated):
                elapsed = lab.poll_clock.at_check(captured)
            snapshot = minute_evidence.capture(db, target.day, target.through, captured)
            revision = _revision(db, target)
        report = minute_execution.evaluate(snapshot)
        # A resume after the last trading window has no subsequent poll. Only attach a clock
        # reading if the same real poll is the gap boundary in the captured DB snapshot.
        gap = report["windows"][-1].get("gap") if elapsed and report["windows"] else None
        if elapsed and gap and not gap.get("next") and not gap["polls"] and gap.get("previous") == elapsed[1]:
            report["closingClock"] = {"lastPollAt": elapsed[1], "capturedAt": elapsed[0], "suspendedMs": elapsed[2]}
        _save(lab, target, activated, captured, clock().astimezone(SHANGHAI), report, revision)
    except Exception as error:
        _failed(lab, target, now, error)
        return min(next_check, now + RETRY)
    return now


async def maintain(lab, stop, clock):
    """Run within the existing worker lifetime. Wake promptly after a system sleep or clock change."""
    wake = None
    while not stop.is_set():
        now = clock()
        if wake is None or now >= wake:
            try:
                wake = await asyncio.to_thread(check, lab, clock)
            except Exception as error:
                log.warning("could not schedule minute acceptance: %s", type(error).__name__)
                wake = now + RETRY
            if wake <= now:
                continue
        delay = min(minute_poll.POLL_INTERVAL_SECONDS, max(0., (wake - clock()).total_seconds()))
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass


def _entry(row):
    return {"day": row["day"], "through": row["through"], "checkedAt": row["checked"],
            "firstCheckedAt": row["first_checked"], "origin": row["origin"],
            "result": row["result"], **json.loads(row["summary"])}


def _session(entry, on_time):
    """Verified books for a subset of closes are not proof of a full day of automatic monitoring."""
    if entry["origin"] == Origin.HISTORY:
        return "HISTORY"
    if entry["through"] != CLOSES[-1]:
        return "RUNNING"
    if entry["result"] != Result.VERIFIED:
        return entry["result"]
    if on_time != len(CLOSES):
        return "CHECK_GAP"
    if entry.get("dueWindows") != len(CLOSES):
        return "COVERAGE_GAP"
    return Result.VERIFIED


def read(db, now, day=None, *, through=None):
    """Read saved evidence, including when due checks have silently stopped. No synthetic checkpoint."""
    now = now.astimezone(SHANGHAI)
    if day:
        date.fromisoformat(day)
    if through is not None and (not day or through not in CLOSES):
        raise ValueError("查询指定验收记录需要交易日和有效的五分钟收线时点")
    latest, upcoming = schedule(now)
    state = db.execute("SELECT * FROM paper_minute_watch WHERE id=1").fetchone()
    recent = []
    for row in db.execute("""
        SELECT c.day,c.through,c.first_checked,c.checked,c.origin,c.result,c.summary,d.checks,d.on_time
        FROM (SELECT day,max(through) AS through,count(*) AS checks,sum(origin='ON_TIME') AS on_time
              FROM paper_minute_checkpoint WHERE checked<=? GROUP BY day ORDER BY day DESC LIMIT 20) d
        JOIN paper_minute_checkpoint c USING(day,through) ORDER BY c.day DESC
        """, (now.isoformat(),)):
        entry = _entry(row)
        recent.append(dict(entry, checks=row["checks"], onTime=row["on_time"],
                           session=_session(entry, row["on_time"]), expected=CLOSES.index(row["through"]) + 1))
    failure = None
    if state and state["failed_at"]:
        failure = {"at": state["failed_at"], "day": state["failed_day"], "through": state["failed_through"],
                   "type": state["failure"]}
    if failure:
        status = "FAILED"
    elif not latest and not upcoming:
        status = "NO_CALENDAR"
    elif not state:
        status = "NOT_STARTED"
    elif latest and not (recent and (recent[0]["day"], recent[0]["through"]) == (latest.day, latest.through)):
        status = "OVERDUE" if now > latest.due + ON_TIME else "DUE"
    else:
        status = "CURRENT"
    selected = day or (recent[0]["day"] if recent else None)
    checks = [_entry(row) for row in db.execute("""
        SELECT day,through,first_checked,checked,origin,result,summary FROM paper_minute_checkpoint
        WHERE day=? AND checked<=? ORDER BY through""", (selected, now.isoformat()))]
    if through is not None:
        # Keep scheduler health current, but never substitute another check or reveal later results in the report.
        checks = [c for c in checks if c["through"] <= through]
        if checks and checks[-1]["through"] != through:
            checks = []
    report = None
    if checks:
        raw = db.execute("SELECT report FROM paper_minute_checkpoint WHERE day=? AND through=?",
                         (selected, checks[-1]["through"])).fetchone()[0]
        try:
            saved = json.loads(zlib.decompress(raw))
            if (not isinstance(saved, dict) or saved.get("day") != selected
                    or not saved.get("windows") or saved.get("through") != checks[-1]["through"]
                    or saved.get("result") != checks[-1]["result"]):
                raise ValueError("验收快照与索引不一致")
            saved["session"] = _session(checks[-1], sum(c["origin"] == Origin.ON_TIME for c in checks))
            if through is None and "orders" not in saved and saved["session"] == "HISTORY":
                books = minute_evidence.historical_ledgers(db, saved, now)
                saved["orders"] = minute_orders.assess(books, saved["windows"], saved["findings"], now,
                                                       historical=True)
            report = saved
        except (zlib.error, ValueError, TypeError, KeyError):
            status = "UNREADABLE"
    return {"asOf": now.isoformat(), "activatedAt": state["activated"] if state else None,
            "status": status, "failure": failure,
            "expected": {"day": latest.day, "through": latest.through, "dueAt": latest.due.isoformat()} if latest else None,
            "nextAt": upcoming.due.isoformat() if upcoming else None,
            "recent": recent, "checks": checks, "report": report}


def inspect(lab, now, day=None, *, through=None):
    """Explicit pre-monitoring review only. Never stand in for a missing, failed or unreadable check."""
    with lab.db() as db:
        db.execute("BEGIN")
        state = read(db, now, day, through=through)
        activated = datetime.fromisoformat(state["activatedAt"]) if state["activatedAt"] else None
        first = schedule(activated)[0] if activated and activated <= now else None
        state["pastDays"] = minute_evidence.historical_days(db, first.day) if first else []
        if through is not None or not day or day not in state["pastDays"] or state["checks"]:
            return state
        snapshot = minute_evidence.capture(db, day, CLOSES[-1], now)
    report = minute_execution.evaluate(snapshot, historical=True)
    state["report"] = dict(report, session=Origin.HISTORY, reconstructed=True)
    return state
