"""Trace issued orders to observable matching opportunities and recorded outcomes, without replay."""
from collections import Counter, defaultdict
from enum import StrEnum
from math import isfinite

from . import minute_continuity
from .engine import EXPIRED_ORDER_REASON, SHANGHAI
from .minute_sources import timestamp


class Outcome(StrEnum):
    FILLED = "FILLED"
    UNFILLED = "UNFILLED"
    EXPIRED = "EXPIRED"
    REPLACED = "REPLACED"
    INACTIVE = "INACTIVE"
    WAITING = "WAITING"
    NO_RESULT = "NO_RESULT"
    UNVERIFIED = "UNVERIFIED"


class Window(StrEnum):
    RECORDED = "RECORDED"
    MISSING = "MISSING"
    INACTIVE = "INACTIVE"
    PENDING = "PENDING"


class Issue(StrEnum):
    NO_WINDOW = "ORDER_NO_WINDOW"
    GAP = "ORDER_GAP"
    EXPIRED = "ORDER_EXPIRED"
    CONFLICT = "ORDER_CONFLICT"
    INVALID_FILL = "ORDER_INVALID_FILL"
    UNVERIFIED = "ORDER_UNVERIFIED"
    NO_RESULT = "ORDER_NO_RESULT"


def _window(at, version, slots, reasons):
    slot = slots.get(at)
    if not slot:
        return {"at": at, "state": Window.PENDING}
    if version in slot["points"]:
        return {"at": at, "state": Window.RECORDED}
    if version in slot["due"]:
        return {"at": at, "state": Window.MISSING, "reason": reasons.get((at, version))}
    return {"at": at, "state": Window.INACTIVE}


def _replacement(ledger, row):
    """Only a recorded replacement of this plan, before a matching point, can explain a withdrawn order."""
    if not row.get("planAt"):
        return None
    for stamp, point in ledger.items():
        if stamp[11:16] <= row["at"]:
            continue
        previous = point["replaced"]
        if previous and previous["planAt"] == row["planAt"] and row["code"] in previous["codes"]:
            return stamp[11:16]
        if any(w["at"] == stamp[11:16] for w in row["windows"]):
            break
    return None


def _outcome(row, event, ledger):
    end = event.get("resolution")
    if end:
        row["resultAt"] = end["at"][11:16]
        if end["action"] == "成交":
            qty, price = end.get("quantity"), end.get("price")
            if type(qty) is not int or qty <= 0 or type(price) not in (int, float) or not isfinite(price) or price <= 0:
                return Outcome.UNVERIFIED
            row.update(quantity=qty, price=price)
            return Outcome.FILLED
        reason = end.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return Outcome.UNVERIFIED
        row["reason"] = reason
        if reason in (EXPIRED_ORDER_REASON, "已错过指定五分钟入场行情"):
            return Outcome.EXPIRED
        return Outcome.UNFILLED
    replaced = _replacement(ledger, row)
    if replaced:
        row["resultAt"] = replaced
        return Outcome.REPLACED
    if any(w["state"] == Window.PENDING for w in row["windows"]):
        return Outcome.WAITING
    if row["windows"] and all(w["state"] == Window.INACTIVE for w in row["windows"]):
        return Outcome.INACTIVE
    return Outcome.NO_RESULT


def _issue(row):
    outcome, windows = row["outcome"], row["windows"]
    if outcome == Outcome.UNVERIFIED:
        return Issue.UNVERIFIED
    if outcome == Outcome.FILLED and not any(w["at"] == row["resultAt"] and w["state"] == Window.RECORDED
                                             for w in windows):
        return Issue.INVALID_FILL
    if not windows:
        return Issue.NO_WINDOW
    if outcome != Outcome.REPLACED and all(w["state"] == Window.MISSING for w in windows):
        return Issue.GAP
    if outcome == Outcome.EXPIRED:
        return Issue.EXPIRED
    if outcome == Outcome.NO_RESULT:
        return Issue.NO_RESULT
    return None


def _trace(version, stamp, code, event, ledger, slots, reasons, now):
    row = {"id": version, "at": stamp[11:16], "code": code, "side": event["side"], "windows": [],
           **{k: event[k] for k in ("availableAt", "planAt", "entryAt") if event.get(k)}}
    available = timestamp(event.get("availableAt"))
    if (not available or available < timestamp(stamp) or available > now or stamp[:10] != row["availableAt"][:10]
            or any(k in event and not event[k] for k in ("entryAt", "planAt"))
            or ("planAt" in row and timestamp(row["planAt"]) > available)):
        return dict(row, outcome=Outcome.UNVERIFIED, issue=Issue.UNVERIFIED)
    for close in minute_continuity.matching_closes(available):
        if "entryAt" not in row or timestamp(row["entryAt"]) == close:
            row["windows"].append(_window(close.strftime("%H:%M"), version, slots, reasons))
    if event.get("conflict"):
        return dict(row, outcome=Outcome.UNVERIFIED, issue=Issue.CONFLICT)
    row["outcome"] = _outcome(row, event, ledger)
    row["issue"] = _issue(row)
    if row["issue"] == Issue.GAP:
        last = row["windows"][-1]["at"]
        row["nextAt"] = next((s["at"] for s in slots.values() if s["at"] > last and version in s["points"]), None)
    return row


def assess(accounts, windows, findings, now, *, historical=False):
    """Only main-ledger signals are orders. Scheduled exits and prior-day settlements have no new signal."""
    slots = {w["at"]: w for w in windows}
    reasons = {(f["at"], version): f.get("reason") for f in findings if f["code"] == "MISSING"
               for version in f["ids"]}
    rows, blocks = [], []
    unreadable = 0
    for version, account in accounts.items():
        ledger = account["ledger"]
        unreadable += len(account["unreadable"])
        for stamp, point in ledger.items():
            if point["blocks"]:
                blocks.append({"id": version, "at": stamp[11:16], "codes": point["blocks"]})
            for code, events in point["events"].items():
                for event in events:
                    if event["action"] == "信号":
                        rows.append(_trace(version, stamp, code, event, ledger, slots, reasons, now))
    rows.sort(key=lambda r: (r["at"], r["id"], r["code"], r["side"]))
    blocks.sort(key=lambda b: (b["at"], b["id"]))
    return {"source": "LEDGER" if historical else "CHECKPOINT", "unreadablePoints": unreadable,
            "issued": len(rows), "outcomes": dict(Counter(r["outcome"] for r in rows)),
            "issues": dict(Counter(r["issue"] for r in rows if r["issue"])),
            "blocked": sum(len(b["codes"]) for b in blocks), "blocks": blocks, "rows": rows}


def add_findings(orders, findings):
    """A missing eligible close already has an account finding. A trading constraint is not a service failure."""
    groups = defaultdict(list)
    for row in orders["rows"]:
        issue = row["issue"]
        if issue and issue != Issue.GAP:
            groups[row["at"], row["id"], issue].append(row["code"])
    for (at, version, issue), codes in groups.items():
        findings.add(at, issue, version, incomplete=issue in (Issue.NO_RESULT, Issue.UNVERIFIED, Issue.CONFLICT),
                     count=len(codes), symbols=tuple(codes[:12]))
