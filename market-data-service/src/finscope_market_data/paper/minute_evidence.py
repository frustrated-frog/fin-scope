"""Read only completed five-minute windows. Release the live DB before unpacking archives."""
import json
import zlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from ..overnight.engine import expected_times
from . import minute_acceptance, minute_continuity, minute_ledger, minute_poll, minute_sources
from .engine import INTERVAL, SHANGHAI
from .minute_sources import timestamp


@dataclass
class Snapshot:
    day: str
    through: str
    now: datetime
    accounts: list
    points: list
    polls: list
    stages: list
    receipts: list
    attempts: list
    continuity: dict


def capture(db, day, through, now):
    """Caller holds a single read transaction. In-flight windows cannot affect an earlier checkpoint."""
    now = now.astimezone(SHANGHAI)
    end = datetime.fromisoformat(day + "T" + through).replace(tzinfo=SHANGHAI)
    if through not in expected_times("15:00") or not minute_poll.trading_date(end.date()):
        raise ValueError("仅支持已确认交易日的五分钟收线")
    deadline = end + INTERVAL
    if now < deadline:
        raise ValueError("验收窗口尚未截止")
    bounds = (day, min(day + "Z", now.isoformat()) if through == "15:00" else deadline.isoformat())
    accounts = []
    for row in db.execute("""
        SELECT a.id,a.started,a.lifecycle,a.book,json_extract(v.spec,'$.codes') AS codes,
               json_extract(v.spec,'$.rule.kind') AS kind,json_type(v.spec,'$.rule.recipe') AS recipe,
               json_extract(a.book,'$.ridgeAllocation.firstSession') AS first_session
        FROM paper_account a JOIN paper_version v USING(id) WHERE a.started<?
        AND json_extract(v.spec,'$.rule.crossCadence') IS NULL ORDER BY a.id
        """, (end.isoformat(),)):
        intervals = minute_poll.running_intervals(db, row["id"], row, day, now)
        accounts.append({"id": row["id"], "python": row["kind"] == "python",
                         "codes": set() if row["recipe"] == "object" else set(json.loads(row["codes"] or "[]")),
                         "firstSession": row["first_session"] or "", "intervals": intervals})
    points = []
    for account in accounts:
        points.extend(db.execute("""
            SELECT p.id,p.at,p.point,d.payload,c.payload FROM paper_point p
            LEFT JOIN paper_decision_input d USING(id,at) LEFT JOIN paper_minute_close_input c USING(id,at)
            WHERE p.id=? AND p.at>=? AND p.at<=? ORDER BY p.at
            """, (account["id"], day, end.isoformat())))
    polls = db.execute("SELECT * FROM paper_minute_poll WHERE started>=? AND started<? ORDER BY started", bounds).fetchall()
    stages = db.execute("SELECT * FROM paper_minute_poll_stage WHERE started>=? AND started<?", bounds).fetchall()
    receipts = db.execute("SELECT started,payload FROM paper_minute_source_poll WHERE started>=? AND started<?",
                          bounds).fetchall()
    attempts = db.execute("""
        SELECT a.id,a.observed,a.started,a.finished,a.outcome,t.quotes_ready,t.evaluating
        FROM paper_minute_account_attempt a LEFT JOIN paper_minute_account_timing t USING(started,id)
        WHERE a.started>=? AND a.started<? ORDER BY a.started,a.id
        """, bounds).fetchall()
    continuity = minute_continuity.read(db, day, day, before=bounds[1])
    return Snapshot(day, through, now, accounts, points, polls, stages, receipts, attempts, continuity)


def _point(at, raw):
    try:
        point = json.loads(raw)
        if isinstance(point, dict) and point.get("at") == at and isinstance(point.get("events"), list) and all(
                isinstance(e, dict) and isinstance(e.get("code"), str) and e["code"]
                and (e.get("action") != "信号" or e.get("side") in ("BUY", "SELL")) for e in point["events"]):
            return point
    except (ValueError, TypeError):
        pass
    return None


def unpack(snapshot):
    """A missing input is still a point. Bad event records cannot prove an absence of signals."""
    accounts = {a["id"]: dict(a, attempts={}, snapshots={}, unreadable=[], actionGaps={}, markGaps={})
                for a in snapshot.accounts}
    for version, observed, started, finished, outcome, quotes, evaluating in snapshot.attempts:
        if version in accounts:
            accounts[version]["attempts"][started] = dict(observed=observed, finished=finished, outcome=outcome,
                                                         quotesReady=quotes, evaluating=evaluating)
    points = defaultdict(list)
    for version, at, raw, full, close in snapshot.points:
        account = accounts[version]
        point = _point(at, raw)
        if point is None or not timestamp(at):
            account["unreadable"].append(at)
        else:
            points[version].append(point)
            for field, target in (("unverifiedActions", "actionGaps"), ("stale", "markGaps")):
                codes = point.get(field)
                if isinstance(codes, list) and codes and all(isinstance(c, str) for c in codes):
                    account[target][at] = set(codes)
        account["snapshots"][at] = None
        payload = close if account["python"] else full
        if payload is not None:
            try:
                account["snapshots"][at] = minute_sources.decode_snapshot(payload)
            except (ValueError, TypeError, zlib.error):
                pass
    for version, account in accounts.items():
        account["ledger"] = minute_ledger.ledger(points[version], snapshot.now, include_orders=True)
    return accounts


def historical_days(db, before):
    """List older ordinary sessions with points or elapsed runs, including wholly missing sessions."""
    versions = [v for v, in db.execute("""
        SELECT a.id FROM paper_account a JOIN paper_version v USING(id)
        WHERE a.started<? AND json_extract(v.spec,'$.rule.crossCadence') IS NULL
        """, (before,))]
    recorded = [d for d, in db.execute("""
        SELECT DISTINCT substr(at,1,10) FROM paper_point
        WHERE id IN (SELECT value FROM json_each(?)) AND at<?
        """, (json.dumps(versions), before))]
    saved = {d for d, in db.execute("SELECT DISTINCT day FROM paper_minute_checkpoint WHERE day<?", (before,))}
    cutoff = datetime.fromisoformat(before).replace(tzinfo=SHANGHAI)
    days = []
    for day in minute_acceptance.due_days(db, versions, cutoff, recorded):
        if day >= before or day in saved:
            continue
        try:
            session = date.fromisoformat(day)
        except ValueError:
            continue
        if session.isoformat() == day and minute_poll.trading_date(session):
            days.append(day)
    return days


def historical_ledgers(db, report, now):
    """Supplement a pre-upgrade historical review only for points named in its saved windows."""
    expected = defaultdict(set)
    day = report["day"]
    for window in report["windows"]:
        at = datetime.fromisoformat(day + "T" + window["at"]).replace(tzinfo=SHANGHAI).isoformat()
        for version in window["points"]:
            expected[version].add(at)
    accounts = {}
    for version, stamps in expected.items():
        points = []
        for at, raw in db.execute("SELECT at,point FROM paper_point WHERE id=? AND at>=? AND at<=? ORDER BY at",
                                  (version, day, max(stamps))):
            if at in stamps and (point := _point(at, raw)) is not None:
                points.append(point)
        ledger = minute_ledger.ledger(points, now, include_orders=True)
        accounts[version] = {"ledger": ledger, "unreadable": stamps.difference(ledger)}
    return accounts
