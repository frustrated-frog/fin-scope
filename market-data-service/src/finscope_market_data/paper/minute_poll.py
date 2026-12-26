"""Keep a compact record even when a shared minute poll produces no account point."""
import asyncio
import json
import logging
import os
import sys
import time
from contextlib import suppress
from datetime import datetime, timedelta
from enum import StrEnum
from math import ceil

from ..forecast.trading_calendar import next_session, previous_session
from ..overnight.engine import expected_times
from .engine import INTERVAL, SHANGHAI

POLL_INTERVAL_SECONDS = 25
RESUME_CHECK_SECONDS = 2
QUOTE_BUDGET_SECONDS = INTERVAL.total_seconds() - POLL_INTERVAL_SECONDS
CLOSE_DELAY = timedelta(seconds=3)
ACTION_TIMEOUT_SECONDS = 10
SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_minute_poll (
    started TEXT PRIMARY KEY, phase TEXT NOT NULL, updated TEXT NOT NULL,
    requested INTEGER, received INTEGER, timed_out INTEGER, latest_bar TEXT);
CREATE TABLE IF NOT EXISTS paper_minute_poll_gap (
    started TEXT NOT NULL, code TEXT NOT NULL, outcome TEXT NOT NULL, last_bar TEXT,
    PRIMARY KEY(started,code));
CREATE TABLE IF NOT EXISTS paper_minute_poll_stage (
    started TEXT NOT NULL, phase TEXT NOT NULL, at TEXT NOT NULL, current_quotes INTEGER,
    PRIMARY KEY(started,phase));
CREATE TABLE IF NOT EXISTS paper_minute_account_attempt (
    started TEXT NOT NULL, id INTEGER NOT NULL, outcome TEXT NOT NULL, observed TEXT, finished TEXT NOT NULL,
    PRIMARY KEY(started,id));
CREATE INDEX IF NOT EXISTS paper_minute_action_attempt ON paper_minute_account_attempt(id,observed,finished)
    WHERE outcome='WAITING_FOR_ACTIONS';
CREATE TABLE IF NOT EXISTS paper_minute_action_gap (
    id INTEGER NOT NULL, observed TEXT NOT NULL, captured TEXT NOT NULL, prices TEXT NOT NULL,
    PRIMARY KEY(id,observed));
CREATE TABLE IF NOT EXISTS paper_minute_account_timing (
    started TEXT NOT NULL, id INTEGER NOT NULL, quotes_ready TEXT NOT NULL, evaluating TEXT NOT NULL,
    PRIMARY KEY(started,id));
"""


class AccountOutcome(StrEnum):
    NO_FRESH_BAR = "NO_FRESH_BAR"
    WINDOW_EXPIRED = "WINDOW_EXPIRED"
    WAITING_FOR_QUOTES = "WAITING_FOR_QUOTES"
    ALREADY_PROCESSED = "ALREADY_PROCESSED"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_FOR_ACTIONS = "WAITING_FOR_ACTIONS"
    STRATEGY_ERROR = "STRATEGY_ERROR"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    COMMITTED = "COMMITTED"


def polling_hours(local):
    clock = local.strftime("%H:%M")
    return "09:35" <= clock <= "11:36" or "13:05" <= clock <= "15:06"


def trading_date(day):
    return next_session(day - timedelta(days=1)) == day


def awake_seconds(now):
    end = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if not trading_date(now.date()) or now < end.replace(hour=9, minute=15):
        return 0
    return max(0, int((end - now).total_seconds()))


def system_guard_seconds(now):
    # Keep the pre-open window and cover the last poll of each session, excluding lunch.
    for start_hour, end_hour, end_minute in ((9, 11, 37), (13, 15, 7)):
        start = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
        end = start.replace(hour=end_hour, minute=end_minute)
        if start <= now < end and trading_date(now.date()):
            return ceil((end - now).total_seconds())
    return 0


async def wait_for_poll(stop, delay):
    """Keep the normal poll cadence, but recheck elapsed time promptly after a wake."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + delay
    expires = time.time() + delay
    while not stop.is_set():
        remaining = min(deadline - loop.time(), expires - time.time())
        if remaining <= 0:
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=min(remaining, RESUME_CHECK_SECONDS))
            return
        except TimeoutError:
            continue


async def guard_trading_hours(stop, clock, *, system_sleep=False):
    """Hold temporary assertions only while the service is running. Never schedule a wake."""
    if sys.platform != "darwin":
        return
    process = None
    until = None
    try:
        while not stop.is_set():
            current = clock()
            duration = system_guard_seconds(current) if system_sleep else awake_seconds(current)
            # A sleeping machine may resume in a different session with the old timer still alive.
            if process is not None and process.returncode is None and (not duration or current >= until):
                with suppress(ProcessLookupError):
                    process.terminate()
                await process.wait()
                process = None
            if duration and (process is None or process.returncode is not None):
                try:
                    process = await asyncio.create_subprocess_exec(
                        "/usr/bin/caffeinate", "-s" if system_sleep else "-i", "-t", str(duration), "-w", str(os.getpid()))
                    until = current + timedelta(seconds=duration)
                except OSError:
                    logging.getLogger(__name__).exception("Could not hold trading-hours sleep assertion")
            if system_sleep and duration:
                await wait_for_poll(stop, min(duration, POLL_INTERVAL_SECONDS))
            else:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL_SECONDS)
                except TimeoutError:
                    pass
    finally:
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            await process.wait()


CLOSED = "已完成收盘估值"
CLOSED_STALE = "已完成收盘估值，部分行情沿用最近估值"
WAITING_QUOTES = "行情缺失或延迟，等待同步"
WAITING_ACTIONS = "已收到行情，等待核验公司行为，暂缓撮合"
ACTION_MISSED = "收盘时公司行为待核验，未结算"


def record_action_gap(db, row, end, captured, prices):
    """Keep the first observed closes separate from orders, book marks and equity points."""
    changed = db.execute(
        """UPDATE paper_account SET status=? WHERE id=? AND revision=? AND lifecycle='RUNNING'""",
        (WAITING_ACTIONS, row["id"], row["revision"]),
    )
    if not changed.rowcount:
        return AccountOutcome.REVISION_CONFLICT
    db.execute(
        "INSERT OR IGNORE INTO paper_minute_action_gap VALUES(?,?,?,?)",
        (row["id"], end.isoformat(), captured.isoformat(), json.dumps(prices, allow_nan=False)),
    )
    return AccountOutcome.WAITING_FOR_ACTIONS


def running_intervals(db, version, account, since, now):
    """Closed runs and the ongoing run. A pause must never create a missed decision."""
    intervals = [(start, end) for start, end in db.execute(
        "SELECT started,ended FROM paper_run_interval WHERE id=? AND ended>=?", (version, str(since)))]
    if account and account["lifecycle"] == "RUNNING":
        intervals.append((json.loads(account["book"]).get("resumedAt", account["started"]), now.isoformat()))
    return intervals


def action_gaps(db, version, since, now):
    # Older polls recorded only the account-level outcome. Never infer historical prices.
    args = (version, str(since), now.isoformat())
    gaps = dict.fromkeys(row[0] for row in db.execute(
        """SELECT DISTINCT observed FROM paper_minute_account_attempt
           WHERE id=? AND observed>=? AND finished<=? AND outcome='WAITING_FOR_ACTIONS'""", args))
    for observed, captured, prices in db.execute(
        "SELECT observed,captured,prices FROM paper_minute_action_gap WHERE id=? AND observed>=? AND captured<=?",
        args,
    ):
        gaps[observed] = {"at": observed, "captured": captured, "prices": json.loads(prices)}
    return gaps


def reconcile_closed(db, now):
    if trading_date(now.date()) and "09:35" <= now.strftime("%H:%M") < "15:00":
        return
    day = now.date() if trading_date(now.date()) and now.hour >= 15 else previous_session(now.date())
    if day is None:
        return
    close = now.replace(year=day.year, month=day.month, day=day.day, hour=15, minute=0,
                        second=0, microsecond=0).isoformat()
    db.execute("""UPDATE paper_account SET status=CASE WHEN json_array_length(book,'$.stale')>0
                    THEN ? ELSE ? END
                  WHERE lifecycle='RUNNING' AND status=? AND json_extract(book,'$.last')=?
                    AND EXISTS (SELECT 1 FROM paper_point p WHERE p.id=paper_account.id AND p.at=?)""",
               (CLOSED_STALE, CLOSED, WAITING_QUOTES, close, close))
    if now < datetime.fromisoformat(close) + INTERVAL:
        return
    db.execute("""UPDATE paper_account SET status=?
                  WHERE lifecycle='RUNNING' AND status IN (?,?) AND started<?
                    AND coalesce(json_extract(book,'$.last'),'')<?
                    AND NOT EXISTS (SELECT 1 FROM paper_point p WHERE p.id=paper_account.id AND p.at=?)
                    AND (EXISTS (SELECT 1 FROM paper_minute_account_attempt a WHERE a.id=paper_account.id
                                 AND a.observed=? AND a.outcome='WAITING_FOR_ACTIONS' AND a.finished<=?)
                      OR EXISTS (SELECT 1 FROM paper_minute_action_gap g WHERE g.id=paper_account.id
                                 AND g.observed=? AND g.captured<=?))""",
               (ACTION_MISSED, WAITING_QUOTES, WAITING_ACTIONS, close, close, close,
                close, now.isoformat(), close, now.isoformat()))


def expected_bar(started):
    local = started.astimezone(SHANGHAI)
    if not polling_hours(local):
        return None
    cutoff = local - CLOSE_DELAY
    times = expected_times(cutoff.strftime("%H:%M"))
    if not times or (local.hour >= 13 and times[-1] < "13:05"):
        return None
    hour, minute = map(int, times[-1].split(":"))
    end = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return end if local - end <= INTERVAL else None


def start(db, stamp):
    at = stamp.isoformat()
    db.execute("INSERT OR IGNORE INTO paper_minute_poll VALUES(?,'SELECTING',?,NULL,NULL,NULL,NULL)", (at, at))


def stage(db, started, at, phase, *, requested=None, received=None, timed_out=None, latest=None, current_quotes=None):
    db.execute("""UPDATE paper_minute_poll SET phase=?,updated=?,requested=coalesce(?,requested),
        received=coalesce(?,received),timed_out=coalesce(?,timed_out),latest_bar=coalesce(?,latest_bar) WHERE started=?""",
               (phase, at.isoformat(), requested, received, timed_out, latest, started.isoformat()))
    db.execute("INSERT OR IGNORE INTO paper_minute_poll_stage VALUES(?,?,?,?)",
               (started.isoformat(), phase, at.isoformat(), current_quotes))


def account_attempt(db, started, version, result, finished):
    outcome, observed = result
    db.execute("INSERT OR IGNORE INTO paper_minute_account_attempt VALUES(?,?,?,?,?)",
               (started.isoformat(), version, outcome, observed.isoformat() if observed else None, finished.isoformat()))


def next_close(at):
    cutoff = at - CLOSE_DELAY
    base = cutoff.replace(minute=cutoff.minute // 5 * 5, second=0, microsecond=0)
    return base + INTERVAL + CLOSE_DELAY


def quote_budget(started, fetching):
    end = expected_bar(started)
    if end is None:
        return 0.
    remaining = (end + INTERVAL - fetching).total_seconds()
    return min(QUOTE_BUDGET_SECONDS, max(0., remaining))


async def quote_batch(codes, fetch, *, timeout=QUOTE_BUDGET_SECONDS, on_progress=None):
    if timeout <= 0:
        return {}, set(codes)
    tasks = {asyncio.create_task(fetch(code)): code for code in codes}
    pending = set(tasks)
    values = {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    # On macOS the event-loop clock can pause during sleep. Never spend the remaining
    # pre-sleep budget after the exchange has moved on to another five-minute bar.
    expires = time.time() + timeout
    try:
        while pending:
            remaining = min(deadline - loop.time(), expires - time.time())
            if remaining <= 0:
                break
            done, waiting = await asyncio.wait(pending, timeout=min(remaining, RESUME_CHECK_SECONDS),
                                               return_when=asyncio.FIRST_COMPLETED)
            if time.time() >= expires or loop.time() >= deadline:
                break
            pending = waiting
            if not done:
                continue
            for task in done:
                try:
                    values[tasks[task]] = task.result()
                except Exception as error:
                    values[tasks[task]] = error
            if on_progress:
                on_progress(values, {tasks[task] for task in done})
        return values, {tasks[task] for task in pending}
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def quote_gaps(db, started, codes, observed, pending, errors, blocked=None):
    expected = expected_bar(started)
    rows = []
    for code in sorted(codes):
        at = observed.get(code)
        if code in pending:
            reason = "TIMEOUT"
        elif code in errors:
            reason = "FETCH_ERROR"
        elif blocked and code in blocked:
            reason = blocked[code]
        elif at is None:
            reason = "NO_CLOSED_BAR"
        elif expected is not None and at < expected:
            reason = "LATE_BAR"
        else:
            continue
        rows.append((started.isoformat(), code, reason, at.isoformat() if at else None))
    db.executemany("INSERT OR IGNORE INTO paper_minute_poll_gap VALUES(?,?,?,?)", rows)


def summary(db, day):
    rows = db.execute("""SELECT phase,requested,received,timed_out FROM paper_minute_poll
        WHERE started>=? AND started<?""", (day, day+"Z")).fetchall()
    return dict(runs=len(rows), complete=sum(r[0] == "COMPLETE" for r in rows),
                timedOut=sum(r[3] or 0 for r in rows))


def attempts(db, day, version):
    rows = db.execute("""
        SELECT a.started,a.outcome,a.observed,a.finished,t.quotes_ready,t.evaluating
        FROM paper_minute_account_attempt a LEFT JOIN paper_minute_account_timing t USING(started,id)
        WHERE a.started>=? AND a.started<? AND a.id=?
        """, (day, day+"Z", version))
    return {start: {"outcome": outcome, "observed": observed, "finished": finished,
                    "quotesReady": quotes, "evaluating": evaluating}
            for start, outcome, observed, finished, quotes, evaluating in rows}


def by_slot(db, day, version):
    bounds = (day, day+"Z")
    rows = db.execute("SELECT * FROM paper_minute_poll WHERE started>=? AND started<? ORDER BY started", bounds)
    stages = db.execute("SELECT * FROM paper_minute_poll_stage WHERE started>=? AND started<?", bounds)
    return group_by_close(rows, stages, attempts(db, day, version))


def group_by_close(rows, stage_rows, account):
    stages = {}
    for started, phase, at, current in stage_rows:
        stages.setdefault(started, {})[phase] = (at, current)
    slots = {}
    for row in rows:
        started = row["started"]
        expected = expected_bar(datetime.fromisoformat(started))
        if expected is None:
            continue
        clock = expected.strftime("%H:%M")
        slot = slots.setdefault(clock, [])
        stages_at = stages.get(started, {})
        fetch_at, _ = stages_at.get("FETCHING", (None, None))
        evaluate_at, current = stages_at.get("EVALUATING", (None, None))
        complete_at, _ = stages_at.get("COMPLETE", (None, None))
        latest = row["latest_bar"]
        slot.append(dict(started=started, phase=row["phase"], latest=latest, requested=row["requested"], current=current,
                         received=row["received"], timedOut=row["timed_out"],
                         batchLate=(datetime.fromisoformat(latest) < expected) if latest else None,
                         fetchAt=fetch_at, evaluateAt=evaluate_at, completeAt=complete_at, account=account.get(started)))
    return slots
