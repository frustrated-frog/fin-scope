"""Atomic historical stock partitions. A completed import is reusable by every research query."""
import argparse
import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta
import logging
from pathlib import Path
import sqlite3

from .discovery.daily_matrix import ZONE
from .forecast.trading_calendar import previous_session
from .providers.http import ProviderHttpClient
from .providers.research_history import STATEMENTS, partition

DB_NAME = "financial-research.db"
MIN_RECENT_VALUES = 3500
LOG = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS partition_log(kind TEXT, day TEXT, fetched TEXT NOT NULL, n INTEGER,
 PRIMARY KEY(kind,day));
CREATE TABLE IF NOT EXISTS valuation(day TEXT, code TEXT, name TEXT, cap REAL, pe REAL, pb REAL,
 PRIMARY KEY(day,code));
CREATE TABLE IF NOT EXISTS filing(period TEXT, code TEXT, name TEXT, announced TEXT, revision TEXT,
 effective TEXT, roe REAL, revenue REAL, profit REAL, PRIMARY KEY(period,code,effective));
CREATE INDEX IF NOT EXISTS filing_effective ON filing(effective);
CREATE TABLE IF NOT EXISTS statement_value(kind TEXT, period TEXT, code TEXT, effective TEXT,
 announced TEXT NOT NULL, revision TEXT NOT NULL, amount REAL, PRIMARY KEY(kind,period,code,effective));
CREATE INDEX IF NOT EXISTS statement_code_period ON statement_value(code,period);
"""


def save(path, kind, day, rows, fetched):
    with closing(sqlite3.connect(path, timeout=20)) as db, db:
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        previous_import = db.execute("SELECT fetched FROM partition_log WHERE kind=? AND day=?", (kind, day)).fetchone()
        if previous_import and (kind == "valuation" or previous_import[0] >= fetched):
            return
        if kind == "valuation":
            db.executemany("INSERT INTO valuation VALUES(?,?,?,?,?,?)", ((day, *r) for r in rows))
        elif kind in STATEMENTS:
            previous = {code: (notice, revision, amount, effective) for code, notice, revision, amount, effective
                        in db.execute("""SELECT code,announced,revision,amount,effective FROM statement_value
                            WHERE kind=? AND period=? ORDER BY effective""", (kind, day))}
            updates = []
            for code, notice, revision, amount in rows:
                prior = previous.get(code)
                if prior and (prior[:3] == (notice, revision, amount) or prior[1] > revision):
                    continue
                effective = revision + "T23:59:59"
                if prior and (revision == prior[1] or effective <= prior[3]):
                    effective = max(fetched, effective)
                updates.append((kind, day, code, effective, notice, revision, amount))
            db.executemany("INSERT INTO statement_value VALUES(?,?,?,?,?,?,?)", updates)
        else:
            previous = {r[0]: r[1:] for r in db.execute("""SELECT code,name,announced,revision,roe,revenue,profit,effective
                FROM filing WHERE period=? AND effective=(SELECT max(b.effective) FROM filing b
                WHERE b.period=filing.period AND b.code=filing.code)""", (day,))}
            for code, name, notice, revision, roe, revenue, profit in rows:
                value = (name, notice, revision, roe, revenue, profit)
                prior = previous.get(code)
                if prior and (prior[:-1] == value or revision < prior[2]):
                    continue
                effective = revision + "T23:59:59"  # provider supplies dates only
                if prior and (revision == prior[2] or effective <= prior[-1]):
                    effective = max(effective, fetched)
                db.execute("INSERT INTO filing VALUES(?,?,?,?,?,?,?,?,?)",
                           (day, code, name, notice, revision, effective, roe, revenue, profit))
        db.execute("INSERT OR REPLACE INTO partition_log VALUES(?,?,?,?)", (kind, day, fetched, len(rows)))


def quarter_ends(end, start=None):
    first = start or date(end.year - 1, 1, 1)
    periods = sorted([date(y, m, d) for y in range(first.year, end.year + 1) for m, d in
                      ((3, 31), (6, 30), (9, 30), (12, 31)) if first <= date(y, m, d) < end], reverse=True)
    return periods if start else periods[:5]


def partition_log(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)
        return {(k, d): f for k, d, f in db.execute("SELECT kind,day,fetched FROM partition_log")}


async def sync(root, start, end, *, filings_only=False, min_values=0):
    path = root / DB_NAME
    done = await asyncio.to_thread(partition_log, path)
    today = str(datetime.now(ZONE).date())
    sessions = []
    day = None if filings_only else previous_session(end + timedelta(days=1))
    while day and day >= start:
        sessions.append(day)
        day = previous_session(day)
    # Close-sensitive data first, before rechecking any old quarterly announcements.
    work = [("valuation", d) for d in sessions[:1]]
    work.extend(("filing", d) for d in quarter_ends(end, start if filings_only else None))
    work.extend(("valuation", d) for d in sessions[1:])
    # Four single quarters also need the preceding cumulative quarter and opening asset balance.
    statement_start = start if filings_only else end - timedelta(days=2 * 366)
    work.extend((kind, d) for d in quarter_ends(end, statement_start) for kind in STATEMENTS)
    pending = []
    for kind, as_of in work:
        last = done.get((kind, str(as_of)))
        if not last or (kind != "valuation" and last[:10] < today):
            pending.append((kind, as_of))
    if not pending:
        return []
    http = ProviderHttpClient(timeout_seconds=15, minimum_interval_seconds=.12)
    failures = []
    try:
        for kind, as_of in pending:
            try:
                rows = await partition(http, kind, as_of)
                if kind == "valuation" and len(rows) < min_values:
                    raise ValueError("盘后估值覆盖不足，保留重试机会")
                await asyncio.to_thread(save, path, kind, str(as_of), rows, datetime.now(ZONE).replace(tzinfo=None).isoformat())
            except (ValueError, TypeError, KeyError, OSError, RuntimeError, sqlite3.Error) as exc:
                LOG.warning("Historical %s %s unavailable: %s", kind, as_of, str(exc)[:140])
                failures.append((kind, as_of))
    finally:
        await http.aclose()
    return failures


def refresh_delay(started, finished, failed):
    """Keep the normal cadence but never sleep through the 18:00 trading-day cutoff."""
    delay = 3600 if failed else 3 * 3600
    gate = started.replace(hour=18, minute=0, second=0, microsecond=0)
    if started >= gate:
        gate += timedelta(days=1)
    remaining = (gate - finished).total_seconds()
    if remaining < delay and previous_session(gate.date() + timedelta(days=1)) == gate.date():
        return max(1, remaining)
    return delay


async def maintain(root, stop, store=None):
    delay = 60
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
            return
        except asyncio.TimeoutError:
            pass
        now = datetime.now(ZONE)
        end = now.date() if now.hour >= 18 else now.date() - timedelta(days=1)
        try:
            first = end - timedelta(days=183)
            failures = await sync(root, first, end, min_values=MIN_RECENT_VALUES)
            if store is not None and not stop.is_set():
                from .factor_library import refresh
                await asyncio.to_thread(refresh, root, store, first, end, now)
            failed = bool(failures)
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
            LOG.warning("Research history import interrupted: %s", str(exc)[:140])
            failed = True
        delay = refresh_delay(now, datetime.now(ZONE), failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--filings-only", action="store_true", help="仅补指定区间的季度财报及披露时间")
    args = parser.parse_args()
    if args.end < args.start or args.end > datetime.now(ZONE).date():
        parser.error("invalid date range")
    raise SystemExit(bool(asyncio.run(sync(args.data, args.start, args.end, filings_only=args.filings_only))))
