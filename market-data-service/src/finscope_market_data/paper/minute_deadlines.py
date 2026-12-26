"""Inspect completion times across ordinary paper accounts without inferring order times from them."""
import json
from math import ceil

from ..overnight.engine import expected_times
from . import minute_ledger, minute_poll
from .engine import INTERVAL, SHANGHAI
from .minute_sources import timestamp


def _events(db, version, day, now):
    # Only read the affected account's event list, never the full set of strategies or holdings.
    points = []
    for at, raw in db.execute("""
        SELECT at, CASE WHEN json_valid(point) THEN
            CASE WHEN json_type(point,'$.events')='array' THEN json_extract(point,'$.events') END END
        FROM paper_point WHERE id=? AND at>=? AND at<? ORDER BY at
        """, (version, day, day + "Z")):
        if raw:
            events = json.loads(raw)
            if all(isinstance(e, dict) and isinstance(e.get("code"), str) and e["code"]
                   and (e.get("action") != "信号" or e.get("side") in ("BUY", "SELL")) for e in events):
                points.append({"at": at, "events": events})
    return {timestamp(at): record["events"] for at, record in minute_ledger.ledger(points, now).items()}


def _signals(events, end, finished):
    late = []
    missing = 0
    for code, items in events.items():
        for event in items:
            if event["action"] != "信号":
                continue
            available = timestamp(event.get("availableAt"))
            if not available or not end <= available <= finished:
                missing += 1
            elif available > end + INTERVAL:
                late.append({"code": code, **event})
    return {"signals": late, "unverifiedSignals": missing}


def review(db, day, now):
    """Count only finished commits and explicit rollbacks, not retries or missing windows."""
    attempts = db.execute("""
        SELECT id,observed,started,finished,outcome FROM paper_minute_account_attempt
        WHERE started>=? AND started<? AND outcome IN (?,?) ORDER BY started,id
        """, (day, day + "Z", minute_poll.AccountOutcome.COMMITTED, minute_poll.AccountOutcome.WINDOW_EXPIRED))
    return evaluate(day, now, attempts, lambda version: _events(db, version, day, now))


def evaluate(day, now, attempts, events_for):
    clocks = set(expected_times("15:00"))
    outcomes = minute_poll.AccountOutcome
    books = set()
    ledgers = {}
    committed = expired = unverified = 0
    details = []
    for version, observed, start, finish, outcome in attempts:
        if outcome not in (outcomes.COMMITTED, outcomes.WINDOW_EXPIRED):
            continue
        end, started, finished = timestamp(observed), timestamp(start), timestamp(finish)
        if (started and started > now) or (finished and finished > now):
            continue
        books.add(version)
        if not end or not started or not finished or not end <= started <= finished:
            unverified += 1
            continue
        end = end.astimezone(SHANGHAI)
        at = end.strftime("%H:%M")
        if end.date().isoformat() != day or at not in clocks or end.second or end.microsecond:
            unverified += 1
            continue
        overtime = (finished - end - INTERVAL).total_seconds()
        if outcome == outcomes.COMMITTED:
            committed += 1
            if overtime <= 0:
                continue
        else:
            expired += 1
        item = {"id": version, "at": at, "started": started.astimezone(SHANGHAI).isoformat(),
                "finished": finished.astimezone(SHANGHAI).isoformat(), "outcome": outcome,
                "overtimeMs": max(0, ceil(overtime * 1000))}
        if outcome == outcomes.COMMITTED:
            if version not in ledgers:
                ledgers[version] = events_for(version)
            if end in ledgers[version]:
                item.update(_signals(ledgers[version][end], end, finished))
        details.append(item)
    return {"accounts": len(books), "committed": committed, "expired": expired, "late": len(details) - expired,
            "unverified": unverified, "rows": sorted(details, key=lambda r: (r["at"], r["id"], r["started"]))}
