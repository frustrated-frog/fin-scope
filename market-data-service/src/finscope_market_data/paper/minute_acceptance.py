"""Audit recorded five-minute decisions without replaying or updating either account."""
import json
from collections import Counter
from datetime import datetime, timedelta
from enum import StrEnum

from ..forecast.trading_calendar import next_session
from ..models import QualityStatus
from ..overnight.engine import expected_times
from . import decision_inputs, minute_ledger, minute_poll, minute_sources
from .engine import INTERVAL, SHANGHAI
from .minute_sources import timestamp


class State(StrEnum):
    INACTIVE = "INACTIVE"
    PENDING = "PENDING"
    MISSING = "MISSING"
    NO_ARCHIVE = "NO_ARCHIVE"
    RECORDED = "RECORDED"


class Result(StrEnum):
    REVIEW = "REVIEW"
    INCOMPLETE = "INCOMPLETE"
    PENDING = "PENDING"
    NO_SAMPLE = "NO_SAMPLE"
    VERIFIED = "VERIFIED"


def _sessions(start, stop, now, days, clocks):
    begin, finish = timestamp(start), timestamp(stop)
    if not begin or not finish:
        return
    finish = min(finish, now)
    session = next_session(begin.date() - timedelta(days=1))
    while session and session <= finish.date():
        day = session.isoformat()
        if day not in days:
            closes = (datetime.fromisoformat(day + "T" + clock).replace(tzinfo=SHANGHAI) for clock in clocks)
            if any(begin < at and at + INTERVAL <= finish for at in closes):
                days.add(day)
        session = next_session(session)


def due_days(db, versions, now, recorded):
    """Include verified trading sessions with a fully elapsed run but no log entries at all."""
    clocks = expected_times("15:00")
    days = set(recorded)
    for version in versions:
        row = db.execute("SELECT started,lifecycle,book FROM paper_account WHERE id=?", (version,)).fetchone()
        if not row:
            continue
        for start, stop in minute_poll.running_intervals(db, version, row, row["started"], now):
            _sessions(start, stop, now, days, clocks)
    return sorted(days, reverse=True)


def _passed(batch, receipt):
    """Reconcile fresh identities, not just the number of matching close labels."""
    if (not receipt or receipt.get("version") != 2 or not batch["requested"]
            or not isinstance(receipt.get("passed"), dict)):
        return None
    outcomes = receipt["outcomes"]
    if sum(outcomes.values()) != batch["requested"]:
        return None
    matches = {}
    for quality, route in ((QualityStatus.FRESH_PRIMARY, "primary"), (QualityStatus.FRESH_FALLBACK, "standby")):
        codes = receipt["passed"].get(quality, ())
        if (not isinstance(codes, (list, tuple)) or len(codes) != outcomes.get(quality, 0)
                or len(codes) > receipt["routes"].get(route, {}).get("OK", 0)):
            return None
        for code in codes:
            if not isinstance(code, str) or code in matches:
                return None
            matches[code] = quality
    return matches if len(matches) == batch["current"] else None


def _bar_time(bar):
    return timestamp(bar[0]) if isinstance(bar, list) and bar else None


def _reason(bars, source, end, seen):
    quality = source.get("quality_status")
    received = timestamp(source.get("retrieved_at"))
    if quality in (QualityStatus.STALE_FALLBACK, QualityStatus.UNAVAILABLE):
        return quality
    if quality not in (QualityStatus.FRESH_PRIMARY, QualityStatus.FRESH_FALLBACK):
        return "UNVERIFIED_SOURCE"
    if source.get("rejected"):
        return "REJECTED"
    if not isinstance(bars, list) or not bars:
        return "NO_CLOSED_BAR"
    last = _bar_time(bars[-1])
    previous = _bar_time(bars[-2]) if len(bars) > 1 else None
    if not received or not last or (len(bars) > 1 and not previous):
        return "MISSING_TIME"
    blocked = decision_inputs.window_rejection(quality, received, end, last, previous)
    if blocked:
        return blocked
    if not seen:
        return "MISSING_TIME"
    if received > seen:
        return "AFTER_SEEN"
    if decision_inputs.review_window(bars) is None:
        return "INVALID_WINDOW"
    return None


def _inputs(snapshot, codes, end, seen, ready, point):
    windows, sources = snapshot["windows"], snapshot["sources"]
    reasons = Counter()
    stocks = []
    for code, bars in windows.items():
        source = sources.get(code, {})
        reason = _reason(bars, source, end, seen)
        if reason:
            reasons[reason] += 1
            label = _bar_time(bars[-1]) if isinstance(bars, list) and bars else None
            stocks.append(minute_ledger.stock(point, code, source, reason, used=True, label=label))
    unverified = reasons["UNVERIFIED_SOURCE"] + reasons["MISSING_TIME"]
    missing = codes.difference(windows)
    for code in missing:
        source = sources.get(code, {})
        stocks.append(minute_ledger.stock(point, code, source, minute_ledger.missing_reason(source), used=False))
    degraded = any(sources.get(c, {}).get("quality_status") in (QualityStatus.STALE_FALLBACK, QualityStatus.UNAVAILABLE)
                   for c in missing)
    wait = decision_inputs.RECOVERY_WAIT if degraded else decision_inputs.PARTIAL_WAIT
    return {
        "stocks": sorted(stocks, key=lambda s: (not s["events"], not s["shares"], not s["used"], s["code"])),
        "verified": len(windows) - sum(reasons.values()), "unverified": unverified,
        "invalid": sum(reasons.values()) - unverified, "reasons": dict(reasons),
        "partial": bool(missing), "early": bool(missing and seen and seen - end < wait),
        "late": bool(ready and ready > end + INTERVAL),
        "mismatch": (not windows or not codes or set(snapshot["universe"]) != codes or not codes.issuperset(windows)
                     or bool(seen and ready and (seen > ready or seen < end + minute_poll.CLOSE_DELAY))),
    }


def _commit(batches, attempts, end):
    for batch in batches:
        attempt = attempts.get(batch["started"])
        if (attempt and attempt["outcome"] == minute_poll.AccountOutcome.COMMITTED
                and timestamp(attempt["observed"]) == end):
            return batch["started"], timestamp(attempt["finished"])
    return None, None


def _first_coverage(batches, passed, attempts, codes, end):
    # An account can dispatch before the whole shared batch has returned.
    eligible = []
    for batch in batches:
        start = batch["started"]
        fresh = passed.get(start)
        if fresh is None or not codes or not codes.issubset(fresh):
            continue
        ready = timestamp(attempts.get(start, {}).get("quotesReady"))
        if ready and timestamp(start) <= ready <= end + INTERVAL:
            eligible.append((ready, timestamp(start)))
    return min(eligible, default=(None, None))


def _shared_coverage(batches, passed, end):
    observed = []
    for batch in batches:
        if not batch["requested"] or batch["current"] != batch["requested"]:
            continue
        at = timestamp(batch["evaluateAt"])
        if at and timestamp(batch["started"]) <= at <= end + INTERVAL:
            observed.append((at, batch))
    if not observed:
        return None
    at, batch = min(observed, key=lambda item: item[0])
    return {"at": at.isoformat(), "count": batch["requested"], "verified": passed[batch["started"]] is not None}


def _gap(batches, attempts):
    if not batches:
        return "NO_POLL"
    if all(b["current"] == 0 and b["requested"] for b in batches):
        return "NO_CURRENT"
    # A later poll may report IN_PROGRESS while an earlier decision is still running.
    # Its final outcome arrives last and must remain visible in the account's gap.
    completed = [(timestamp(attempt["finished"]) or timestamp(b["started"]), b["started"], attempt["outcome"])
                 for b in batches if (attempt := attempts.get(b["started"]))]
    return max(completed)[2] if completed else None


def _check(account, end, now, batches, passed):
    at, deadline = end.isoformat(), end + INTERVAL
    active = at >= account.get("firstSession", "") and minute_poll.trading_date(end.date()) and any(
        start < at and min(now, deadline).isoformat() <= stop for start, stop in account["intervals"])
    check = {"id": account["id"], "due": active and now >= deadline}
    attempts = account["attempts"]
    if at not in account["snapshots"]:
        state = State.PENDING if active else State.INACTIVE
        if check["due"]:
            state = State.MISSING
            check["gap"] = _gap(batches, attempts)
        return dict(check, state=state)

    started, finished = _commit(batches, attempts, end)
    check.update(started=started, finishedAt=finished.isoformat() if finished else None)
    snapshot = account["snapshots"][at]
    if snapshot is None:
        return dict(check, state=State.NO_ARCHIVE)
    codes = account["codes"] or set(snapshot["universe"])
    seen, ready = timestamp(snapshot.get("seen")), timestamp(snapshot.get("ready"))
    check.update(state=State.RECORDED, seenAt=seen.isoformat() if seen else None, readyAt=ready.isoformat() if ready else None)
    check.update(_inputs(snapshot, codes, end, seen, ready, account["ledger"].get(at, {})))
    fresh = passed.get(started)
    if fresh is not None:
        used = {c: snapshot["sources"].get(c, {}).get("quality_status") for c in snapshot["windows"]}
        excluded = account.get("actionGaps", {}).get(at, set())
        if used != {c: fresh[c] for c in codes.intersection(fresh) - excluded}:
            check["mismatch"] = True
    dispatched = timestamp(attempts.get(started, {}).get("quotesReady"))
    if ((finished and ready and finished < ready) or (started and seen and timestamp(started) > seen)
            or (dispatched and seen and dispatched > seen)):
        check["mismatch"] = True
    first, start = _first_coverage(batches, passed, attempts, codes, end)
    check.update(firstFullAt=first.isoformat() if first else None,
                 recovered=bool(check["partial"] and start and finished and start > finished))
    return check


def _account(db, day, now, version, snapshots, points, polls):
    row = db.execute("""
        SELECT a.started,a.lifecycle,a.book,json_extract(v.spec,'$.codes') AS codes
        FROM paper_account a JOIN paper_version v USING(id) WHERE a.id=?
        """, (version,)).fetchone()
    attempts = ({b["started"]: b["account"] for batches in polls.values() for b in batches if b["account"]}
                if version == 1 else minute_poll.attempts(db, day, version))
    return {"id": version, "snapshots": snapshots, "attempts": attempts,
            "ledger": minute_ledger.ledger(points, now),
            "codes": set(json.loads(row["codes"])) if row and row["codes"] else set(),
            "intervals": minute_poll.running_intervals(db, version, row, day, now)}


def _summary(account, checks):
    rows = [r for r in checks if r["id"] == account["id"]]
    recorded = [r for r in rows if r["state"] == State.RECORDED]
    inputs = Counter()
    for r in recorded:
        inputs.update(minute_sources.decision(account["snapshots"][r["at"]]))
    return {
        "id": account["id"], "due": sum(r["due"] for r in rows),
        "pending": sum(r["state"] == State.PENDING for r in rows),
        "missing": sum(r["state"] == State.MISSING for r in rows),
        "points": sum(r["state"] in (State.NO_ARCHIVE, State.RECORDED) for r in rows),
        "archived": len(recorded),
        "timed": sum(bool(r["seenAt"] and r["readyAt"] and r["finishedAt"]) for r in recorded),
        **{k: inputs[k] for k in ("expected", "used", "cached", "unusedCached", "standby")},
        **{k: sum(r[k] for r in recorded) for k in ("verified", "invalid", "unverified", "partial", "early",
                                                  "late", "mismatch", "recovered")},
    }


def _result(summaries, closed, reconciled, runs):
    if any(s["missing"] or s["partial"] or s["invalid"] or s["late"] or s["mismatch"] for s in summaries):
        return Result.REVIEW
    if not any(s["points"] or s["pending"] for s in summaries):
        return Result.NO_SAMPLE
    if not closed:
        return Result.PENDING
    if (not runs or reconciled != runs
            or any(s["timed"] != s["points"] or s["unverified"] for s in summaries)):
        return Result.INCOMPLETE
    return Result.VERIFIED


def review(db, day, now, audit, polls, receipts, books):
    """Attach per-close evidence only to the dedicated read-only source report."""
    accounts = [_account(db, day, now, key, inputs, points, polls) for key, (inputs, points) in books.items()]
    return assess(day, now, audit, polls, receipts, accounts)


def assess(day, now, audit, polls, receipts, accounts, *, include_coverage=False):
    """Use identical input and timing checks for manual inspection and the automatic read snapshot."""
    passed = {b["started"]: _passed(b, receipts.get(b["started"])) for rows in polls.values() for b in rows}
    checks = []
    for slot in audit["slots"]:
        end = datetime.fromisoformat(f'{day}T{slot["at"]}').replace(tzinfo=SHANGHAI)
        batches = polls.get(slot["at"], ())
        slot["checks"] = []
        for account in accounts:
            check = _check(account, end, now, batches, passed)
            slot["checks"].append(check)
            checks.append(dict(check, at=end.isoformat()))
        slot["sharedFull"] = _shared_coverage(batches, passed, end)
        if include_coverage:
            slot["reconciled"] = sum(passed[b["started"]] is not None for b in batches)
    summaries = [_summary(a, checks) for a in accounts]
    closed = now >= datetime.fromisoformat(day + "T15:00").replace(tzinfo=SHANGHAI) + INTERVAL
    reconciled = sum(matches is not None for matches in passed.values())
    return {"result": _result(summaries, closed, reconciled, audit["polls"]["runs"]),
            "closed": closed, "reconciled": reconciled, "accounts": summaries}
