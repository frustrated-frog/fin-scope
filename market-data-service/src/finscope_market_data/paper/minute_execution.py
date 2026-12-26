"""End-of-window acceptance of ordinary simulation. Never execute a strategy or synthesize a fill."""
from collections import Counter
from datetime import datetime

from ..overnight.engine import expected_times
from . import minute_acceptance, minute_continuity, minute_deadlines, minute_evidence, minute_orders, minute_poll, minute_sources
from .engine import SHANGHAI
from .minute_acceptance import Result, State
from .minute_sources import timestamp


class Findings:
    """Group shared outages once per close while retaining every affected account."""

    def __init__(self):
        self.rows = {}
        self.review = False

    def add(self, at, code, version=None, *, incomplete=False, **detail):
        key = (at, code, *detail.items())
        row = self.rows.setdefault(key, {"at": at, "code": code, "ids": [], "incomplete": incomplete, **detail})
        if version is not None and version not in row["ids"]:
            row["ids"].append(version)
        if not incomplete:
            self.review = True

    def result(self, accounts, closed):
        if self.review:
            return Result.REVIEW
        if not any(a["points"] or a["due"] for a in accounts):
            return Result.NO_SAMPLE
        if self.rows:
            return Result.INCOMPLETE
        return Result.VERIFIED if closed else Result.PENDING


def _coverage(slots, polls):
    periods = []
    for name, morning in (("AM", True), ("PM", False)):
        part = [s for s in slots if (s["at"] < "12:00") == morning]
        if not part:
            continue
        batches = [b for s in part for b in polls.get(s["at"], ())]
        measured = [b for b in batches if None not in (b["requested"], b["received"], b["current"])]
        full = [s["sharedFull"] for s in part if s["sharedFull"]]
        periods.append({"period": name, "slots": len(part), "polled": sum(bool(polls.get(s["at"])) for s in part),
                        "full": len(full), "verifiedFull": sum(f["verified"] for f in full),
                        "polls": len(batches), "measured": len(measured),
                        **{k: sum(b[k] for b in measured) for k in ("requested", "received", "current")}})
    return periods


def _window(snapshot, slot, batches, receipts):
    at = slot["at"]
    checks = slot["checks"]
    tracked = [receipts[b["started"]] for b in batches if b["started"] in receipts]
    measured = [b for b in batches if b["current"] is not None and b["requested"]]
    best = max(measured, key=lambda b: b["current"] / b["requested"], default=None)
    item = {"at": at, "due": [c["id"] for c in checks if c["due"]],
            "points": [c["id"] for c in checks if c["state"] in (State.RECORDED, State.NO_ARCHIVE)],
            "archived": [c["id"] for c in checks if c["state"] == State.RECORDED],
            "polls": len(batches), "tracked": len(tracked), "reconciled": slot["reconciled"],
            "sharedFull": slot["sharedFull"],
            "best": {"current": best["current"], "requested": best["requested"]} if best else None,
            "blocked": sum(r["outcomes"].get("STALE_FALLBACK", 0) for r in tracked) if tracked else None}
    if not batches and item["due"]:
        end = datetime.fromisoformat(snapshot.day + "T" + at).replace(tzinfo=SHANGHAI)
        item["gap"] = minute_continuity.trace(snapshot.continuity, end)
    return item


def _polls(snapshot, receipts, polls, slots, findings):
    phases = Counter(row["phase"] for row in snapshot.polls)
    starts = {r["started"] for r in snapshot.polls}
    valid = set()
    for slot in slots:
        at = slot["at"]
        batches = polls.get(at, ())
        valid.update(b["started"] for b in batches)
        if not batches and any(c["due"] for c in slot["checks"]):
            findings.add(at, "NO_POLL", incomplete=True)
        if len(batches) > slot["reconciled"]:
            findings.add(at, "UNVERIFIED_POLL", incomplete=True, count=len(batches) - slot["reconciled"])
        for batch in batches:
            start = batch["started"]
            if batch["phase"] == "FAILED":
                findings.add(at, "FAILED_POLL")
            elif batch["phase"] != "COMPLETE":
                findings.add(at, "UNFINISHED_POLL", incomplete=True)
            receipt = receipts.get(start)
            if receipt and not minute_sources.complete_timings(receipt):
                findings.add(at, "UNVERIFIED_LATENCY", incomplete=True)
    outside = len(starts - valid)
    orphaned = len(receipts.keys() - starts)
    if outside or orphaned:
        findings.add(None, "OUTSIDE_POLL", incomplete=True, count=outside + orphaned)
    return {"runs": len(starts), "complete": phases["COMPLETE"], "failed": phases["FAILED"],
            "unfinished": len(starts) - phases["COMPLETE"] - phases["FAILED"],
            "tracked": len(starts & receipts.keys()), "reconciled": sum(s["reconciled"] for s in slots),
            "outsideWindow": outside, "orphaned": orphaned}


def _inputs(at, check, account, findings):
    version = check["id"]
    if check["state"] == State.MISSING:
        findings.add(at, "MISSING", version, reason=check["gap"])
        return
    if check["state"] in (State.INACTIVE, State.PENDING):
        return
    if not check.get("started") or not check.get("finishedAt"):
        findings.add(at, "UNVERIFIED_COMMIT", version, incomplete=True)
    else:
        attempt = account["attempts"][check["started"]]
        dispatch, evaluation = timestamp(attempt["quotesReady"]), timestamp(attempt["evaluating"])
        start, finish = timestamp(check["started"]), timestamp(check["finishedAt"])
        seen = timestamp(check.get("seenAt"))
        if not dispatch or not evaluation:
            findings.add(at, "UNVERIFIED_COMMIT", version, incomplete=True)
        elif not start <= dispatch <= evaluation <= finish or (seen and evaluation > seen):
            findings.add(at, "TIMING_MISMATCH", version)
    if check["state"] == State.NO_ARCHIVE:
        findings.add(at, "NO_ARCHIVE", version, incomplete=True)
        return
    if check["unverified"] or not check["seenAt"] or not check["readyAt"]:
        findings.add(at, "UNVERIFIED_INPUT", version, incomplete=True)
    if check["partial"]:
        missing = sorted(s["code"] for s in check["stocks"] if not s["used"])
        findings.add(at, "PARTIAL", version, count=len(missing), symbols=tuple(missing[:12]),
                     firstFullAt=check["firstFullAt"], finishedAt=check["finishedAt"],
                     recovered=check["recovered"], early=check["early"])
    for flag, code in (("late", "LATE_INPUT"), ("mismatch", "INPUT_MISMATCH")):
        if check[flag]:
            findings.add(at, code, version)
    for reason, count in check["reasons"].items():
        if reason not in ("UNVERIFIED_SOURCE", "MISSING_TIME"):
            symbols = tuple(sorted(s["code"] for s in check["stocks"] if s["used"] and s["reason"] == reason))
            findings.add(at, "INVALID_INPUT", version, reason=reason, count=count, symbols=symbols[:12])


def _recovery(account, end):
    """Only follow pre-existing signals in the same day's ledger. A rollback created no new orders."""
    points = [(timestamp(at), row["events"]) for at, row in account["ledger"].items()]
    following = min((at for at, _ in points if at > end), default=None)
    orders = []
    for at, events in points:
        if at >= end:
            continue
        for code, items in events.items():
            for item in items:
                if item["action"] != "信号":
                    continue
                available = timestamp(item.get("availableAt"))
                if not available or not at <= available <= end:
                    continue
                resolution = item.get("resolution")
                if resolution and timestamp(resolution["at"]) < end:
                    continue
                orders.append({"code": code, "side": item["side"], "availableAt": item["availableAt"],
                               "resolution": resolution})
    return {"nextAt": following.isoformat() if following else None, "priorOrders": orders,
            "unreadablePoints": len(account["unreadable"])}


def _deadlines(snapshot, accounts, findings):
    commits = Counter()
    attempts = []
    errors = 0
    for version, observed, start, finish, outcome, _, _ in snapshot.attempts:
        if version not in accounts:
            continue
        attempts.append((version, observed, start, finish, outcome))
        finished = timestamp(finish)
        if finished and finished > snapshot.now:
            findings.add(None, "UNVERIFIED_DEADLINE", version, incomplete=True)
        if outcome == minute_poll.AccountOutcome.COMMITTED:
            end = timestamp(observed)
            if end:
                commits[version, end.astimezone(SHANGHAI).isoformat()] += 1
        elif outcome == minute_poll.AccountOutcome.STRATEGY_ERROR:
            errors += 1
            expected = minute_poll.expected_bar(timestamp(start))
            findings.add(expected.strftime("%H:%M") if expected else None, "STRATEGY_ERROR", version)
    for (version, at), n in commits.items():
        if n != 1 or at not in accounts[version]["snapshots"]:
            findings.add(at[11:16], "LEDGER_MISMATCH", version)
    for account in accounts.values():
        for at in account["unreadable"]:
            findings.add(at[11:16], "UNREADABLE_POINT", account["id"], incomplete=True)
        for at, codes in account["actionGaps"].items():
            findings.add(at[11:16], "ACTION_GAP", account["id"], count=len(codes), symbols=tuple(sorted(codes)[:12]))
        for at, codes in account["markGaps"].items():
            if account["snapshots"][at] is None:
                findings.add(at[11:16], "MARK_GAP", account["id"], count=len(codes), symbols=tuple(sorted(codes)[:12]))

    def events_for(version):
        return {timestamp(at): row["events"] for at, row in accounts[version]["ledger"].items()}

    result = minute_deadlines.evaluate(snapshot.day, snapshot.now, attempts, events_for)
    if result["unverified"]:
        findings.add(None, "UNVERIFIED_DEADLINE", incomplete=True, count=result["unverified"])
    result["errors"] = errors
    result["lateSignals"] = 0
    result["unverifiedSignalRows"] = 0
    for row in result["rows"]:
        version, at = row["id"], row["at"]
        if row["outcome"] == minute_poll.AccountOutcome.WINDOW_EXPIRED:
            findings.add(at, "EXPIRED", version)
            end = datetime.fromisoformat(snapshot.day + "T" + at).replace(tzinfo=SHANGHAI)
            row.update(_recovery(accounts[version], end))
        else:
            findings.add(at, "LATE_FINISH", version)
            result["lateSignals"] += len(row.get("signals", ()))
            if "signals" not in row or row.get("unverifiedSignals"):
                result["unverifiedSignalRows"] += 1
    return result


def evaluate(snapshot, *, historical=False):
    accounts = minute_evidence.unpack(snapshot)
    polls = minute_poll.group_by_close(snapshot.polls, snapshot.stages, {})
    receipts = minute_sources.decode_receipts(snapshot.receipts)
    slots = [{"at": at} for at in expected_times(snapshot.through)]
    audit = {"slots": slots, "polls": {"runs": len(snapshot.polls)}}
    acceptance = minute_acceptance.assess(snapshot.day, snapshot.now, audit, polls, receipts, accounts.values(),
                                          include_coverage=True)
    findings = Findings()
    summary = _polls(snapshot, receipts, polls, slots, findings)
    for slot in slots:
        for check in slot["checks"]:
            _inputs(slot["at"], check, accounts[check["id"]], findings)
    deadlines = _deadlines(snapshot, accounts, findings)
    windows = [_window(snapshot, slot, polls.get(slot["at"], ()), receipts) for slot in slots]
    orders = minute_orders.assess(accounts, windows, findings.rows.values(), snapshot.now, historical=historical)
    minute_orders.add_findings(orders, findings)
    active = [dict(a, python=accounts[a["id"]]["python"]) for a in acceptance["accounts"] if a["points"] or a["due"]]
    totals = {k: sum(a[k] for a in active) for k in (
        "due", "missing", "points", "archived", "timed", "expected", "used", "cached", "unusedCached",
        "standby", "verified", "unverified", "invalid", "partial", "early", "late", "mismatch", "recovered")}
    closed = snapshot.through == "15:00"
    return {"day": snapshot.day, "through": snapshot.through, "closed": closed,
            "result": findings.result(active, closed), "accounts": active, "totals": totals,
            "polls": summary, "feed": minute_sources.summarize(receipts[b["started"]] for b in snapshot.polls
                                                              if b["started"] in receipts),
            "coverage": _coverage(slots, polls), "deadlines": deadlines,
            "windows": windows, "orders": orders,
            "findings": sorted(findings.rows.values(), key=lambda r: (r["incomplete"], r["at"] or "", r["code"]))}
