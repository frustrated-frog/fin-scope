"""Keep a compact record even when a shared minute poll produces no account point."""
import asyncio

from .engine import INTERVAL


POLL_INTERVAL_SECONDS = 25
QUOTE_BUDGET_SECONDS = INTERVAL.total_seconds() - POLL_INTERVAL_SECONDS
SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_minute_poll (
    started TEXT PRIMARY KEY, phase TEXT NOT NULL, updated TEXT NOT NULL,
    requested INTEGER, received INTEGER, timed_out INTEGER, latest_bar TEXT);
CREATE TABLE IF NOT EXISTS paper_minute_poll_gap (
    started TEXT NOT NULL, code TEXT NOT NULL, outcome TEXT NOT NULL, last_bar TEXT,
    PRIMARY KEY(started,code));
"""


def start(db, stamp):
    at = stamp.isoformat()
    db.execute("INSERT OR IGNORE INTO paper_minute_poll VALUES(?,'SELECTING',?,NULL,NULL,NULL,NULL)", (at, at))


def stage(db, started, at, phase, *, requested=None, received=None, timed_out=None, latest=None):
    db.execute("""UPDATE paper_minute_poll SET phase=?,updated=?,requested=coalesce(?,requested),
        received=coalesce(?,received),timed_out=coalesce(?,timed_out),latest_bar=coalesce(?,latest_bar) WHERE started=?""",
               (phase, at.isoformat(), requested, received, timed_out, latest, started.isoformat()))


async def quote_batch(codes, fetch, *, timeout=QUOTE_BUDGET_SECONDS):
    if not codes:
        return {}, set()
    tasks = {asyncio.create_task(fetch(code)): code for code in codes}
    pending = set(tasks)
    try:
        done, pending = await asyncio.wait(tasks, timeout=timeout)
        ordered = sorted(done, key=tasks.__getitem__)
        values = await asyncio.gather(*ordered, return_exceptions=True)
        return dict(zip((tasks[task] for task in ordered), values)), {tasks[task] for task in pending}
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


def quote_gaps(db, started, codes, observed, pending, errors):
    latest = max(observed.values(), default=None)
    rows = []
    for code in sorted(codes):
        at = observed.get(code)
        if code in pending:
            reason = "TIMEOUT"
        elif code in errors:
            reason = "FETCH_ERROR"
        elif at is None:
            reason = "NO_CLOSED_BAR"
        elif at != latest:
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
