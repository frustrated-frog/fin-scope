"""Opening dispatch for frozen market-wide daily accounts, independent of the private portfolio."""

import asyncio
import json
import logging
import sqlite3
from datetime import datetime, time, timedelta

from . import cross_live, minute_poll, research_rights
from . import cross_opening_log as journal
from .cross_opening_log import Phase
from .opening_feed import attach_quote_audit, opening_window, ready_to_match

log = logging.getLogger(__name__)


def delay(stamp):
    """Target the first completed bar and the existing partial-quote cutover exactly."""
    if stamp.hour != 9 or not minute_poll.trading_date(stamp.date()):
        return 30
    first = stamp.replace(minute=35, second=3, microsecond=0)
    partial = stamp.replace(minute=39, second=30, microsecond=0)
    deadline = stamp.replace(minute=40, second=0, microsecond=0)
    if stamp < first:
        return min(30, (first - stamp).total_seconds())
    if stamp < partial:
        return min(4, (partial - stamp).total_seconds())
    if stamp < deadline:
        return min(2, (deadline - stamp).total_seconds())
    return 30


def frozen(rows, stamp):
    plans = []
    for row in rows:
        try:
            book = json.loads(row["book"])
            if (
                "personalProfile" not in book
                and not book.get("costTrial")
                and cross_live.plan_valid(book, stamp)
            ):
                plans.append((row, book, set(cross_live.quote_codes(book))))
        except (ValueError, KeyError, TypeError):
            log.exception("Invalid frozen opening plan for account %s", row["id"])
    return plans


def prepare(paper, target):
    """Keep a trace even if the host is asleep for the entire next opening."""
    if target is None or hasattr(paper, "source_path"):
        return
    stamp = datetime.combine(target, time(9, 29), cross_live.SHANGHAI)
    plans = frozen(cross_live.accounts(paper), stamp)
    if plans:
        with paper.db() as db:
            journal.register(db, plans, stamp, polling=False)


async def quote(paper, db, code, stamp, end, deadline):
    trace, bar = [], None
    started = cross_live.now()
    if started >= deadline:
        return None, trace
    try:
        async with asyncio.timeout(min(10.0, (deadline - started).total_seconds())):
            bars, replies = await paper.opening_feed.collect({code}, stamp, cross_live.now)
        trace = replies.get(code, [])
        if journal.eligible(bars.get(code), code, end):
            bar = bars[code]
        reason = "首根五分钟行情校验未通过" if code in bars else "行情源未返回取价回执"
    except TimeoutError:
        reason = "开盘取价超时"
    except Exception:
        log.exception("Opening quote failed for %s on %s", code, stamp.date())
        reason = "开盘取价异常"
    received = cross_live.now()
    if received >= deadline:
        reason, bar = "行情到达时撮合已截止", None
    if not trace or (not bar and trace[-1].get("result") == "取得合格行情"):
        trace = [
            *trace,
            {
                "requestedAt": started.isoformat(),
                "receivedAt": received.isoformat(),
                "host": "opening",
                "result": reason if not bar else "取得合格行情",
            },
        ]
    try:
        with db:
            return bar, journal.record(db, code, end, received, bar, trace)
    except Exception:
        log.exception("Opening quote audit failed for %s", code)
        return bar, trace


async def refresh_rights(paper, book, end, deadline):
    """A slow rights lookup must not stall unrelated books or consume the last second."""
    day = str(end.date())
    budget = min(8.0, max(0.0, (deadline - cross_live.now()).total_seconds() - 1.0))
    try:
        async with asyncio.timeout(budget):
            await research_rights.refresh(paper, book, day, only_current=True)
    except TimeoutError:
        research_rights.capture(book, day)
        research_rights.apply(book, day)
        log.info("Opening rights pending for %s, retry at close", day)
        return True
    return any(
        c["day"] == day and research_rights.needs_check(c) for c in book.get("entitlements", {}).values()
    )


def commit(db, row, book, point, end, deadline, pending, missing):
    day = str(end.date())
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = cross_live.now()
        if not end <= current < deadline:
            journal.mark(db, day, row["id"], Phase.LATE_WRITE, current)
            return
        saved = cross_live.save_observation(db, row, book, "开盘撮合完成，等待有效收盘", point)
        current = cross_live.now()
        if not end <= current < deadline:
            db.rollback()
            journal.mark(db, day, row["id"], Phase.LATE_WRITE, current)
            return
        journal.mark(
            db,
            day,
            row["id"],
            Phase.MATCHED if saved else Phase.CONFLICT,
            current,
            pending=pending,
            missing=missing if saved else None,
        )


async def dispatch(paper, db, plan, requests, restored, stamp, end, deadline):
    row, book, codes = plan
    day = str(end.date())
    try:
        bars, attempts = {}, {}
        for code in sorted(codes):
            bar, trace = restored[code] if code in restored else await requests[code]
            if bar:
                bars[code] = bar
            attempts[code] = trace
        current = cross_live.now()
        if not ready_to_match(codes, bars, stamp, current):
            with db:
                journal.mark(db, day, row["id"], Phase.WAITING, current)
            return
        with db:
            journal.mark(db, day, row["id"], Phase.VERIFYING, current)
        pending = await refresh_rights(paper, book, end, deadline)
        current = cross_live.now()
        if not end <= current < deadline:
            return
        matcher = (
            cross_live.match_weight_open if book["crossPlan"].get("targetExecution") else cross_live.match_open
        )
        point = matcher(book, bars, end, current, json.loads(row["spec"])["capital"])
        attach_quote_audit(point["events"], bars, attempts)
        commit(db, row, book, point, end, deadline, pending, journal.gaps(codes - bars.keys(), attempts))
    except Exception:
        log.exception("Opening processing failed for account %s on %s", row["id"], day)
        try:
            with db:
                journal.mark(db, day, row["id"], Phase.ERROR, cross_live.now())
        except sqlite3.Error:
            log.exception("Opening error audit failed for account %s", row["id"])


async def execute(paper, rows, stamp):
    if (
        hasattr(paper, "source_path")
        or not minute_poll.trading_date(stamp.date())
        or not time(9, 29) <= stamp.time() < time(9, 40)
    ):
        return
    plans = frozen(rows, stamp)
    if not plans:
        return
    end = stamp.replace(hour=9, minute=35, second=0, microsecond=0)
    deadline = end + timedelta(minutes=5)
    polling = opening_window(stamp) and stamp >= end + timedelta(seconds=3)
    codes = set().union(*(plan[2] for plan in plans))
    with paper.db() as db:
        # Synchronous transactions finish before every await, including the registration below.
        db.execute("PRAGMA busy_timeout=200")
        with db:
            journal.register(db, plans, stamp, polling=polling)
        if not polling:
            return
        restored = journal.restore(db, codes, end, stamp)
        # All consumers share a request per instrument. No global quote or rights barrier.
        async with asyncio.TaskGroup() as workers:
            requests = {
                c: workers.create_task(quote(paper, db, c, stamp, end, deadline))
                for c in sorted(codes - restored.keys())
            }
            for plan in plans:
                workers.create_task(dispatch(paper, db, plan, requests, restored, stamp, end, deadline))
