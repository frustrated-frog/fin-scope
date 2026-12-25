"""Source receipts for shared minute polls, separate from committed account inputs."""
import json
from collections import Counter, defaultdict
from zlib import decompress

from ..models import QualityStatus
from .engine import SHANGHAI

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_minute_source_poll (
    started TEXT PRIMARY KEY REFERENCES paper_minute_poll(started),
    payload TEXT NOT NULL CHECK(json_valid(payload)));
"""

_ROUTES = {"TENCENT_MINUTE_PRIMARY": "primary", "TENCENT_MINUTE_STANDBY": "standby"}
_ERRORS = {
    "LATE_BAR", "MISSING_TARGET", "EMPTY_DATA", "CIRCUIT_OPEN", "DNS_ERROR", "TIMEOUT",
    "CONNECTION_ERROR", "LOCAL_QUEUE_TIMEOUT", "REQUEST_BUDGET_EXCEEDED", "SCHEMA_DRIFT",
    "BAR_IDENTITY_MISMATCH", "HTTP_429",
}


def _result(attempt):
    if attempt.success:
        return "OK"
    reason = attempt.error_type or ""
    if reason in _ERRORS:
        return reason
    if reason.startswith("HTTP_") and len(reason) == 8 and reason[5:].isdigit():
        return "HTTP_" + reason[5] + "XX"
    return "OTHER"


def route_trace(envelope):
    # No hostnames, exception messages, URLs, or arbitrary provider identifiers.
    return [(_ROUTES.get(a.provider_code, "other"), _result(a), a.duration_ms, a.latest_bar)
            for a in getattr(envelope, "attempts", ())]


def _outcome(window, pending, current):
    if pending:
        return "TIMEOUT"
    if isinstance(window, BaseException):
        return "FETCH_ERROR"
    if getattr(window, "blocked", None):
        return window.blocked
    if not current:
        return "LATE_BAR" if window else "NO_CLOSED_BAR"
    quality = getattr(window, "source", {}).get("quality_status")
    if quality in (QualityStatus.FRESH_PRIMARY, QualityStatus.FRESH_FALLBACK):
        return QualityStatus(quality).value
    return "UNVERIFIED_SOURCE"


def record(db, started, codes, data, pending, current):
    """One outcome per subscription. An instrument can have more than one route event."""
    outcomes = Counter()
    routes = defaultdict(Counter)
    failures = defaultdict(list)
    delayed = {}
    max_age = None
    max_ms = None
    for code in sorted(codes):
        window = data.get(code)
        outcome = _outcome(window, code in pending, code in current)
        outcomes[outcome] += 1
        age = getattr(window, "stale_age_seconds", None)
        if outcome == "STALE_FALLBACK" and age is not None:
            max_age = max(age, max_age or 0)
        for route, result, ms, latest in getattr(window, "route_trace", ()):
            routes[route][result] += 1
            if latest is not None:
                delayed[route] = max(delayed.get(route, ""), latest.astimezone(SHANGHAI).isoformat())
            if result != "CIRCUIT_OPEN":
                max_ms = max(ms, max_ms or 0)
            if result != "OK":
                failures[route + "/" + result].append(code)
    receipt = {
        "outcomes": outcomes, "routes": routes, "maxStaleSeconds": max_age,
        "maxDurationMs": max_ms, "failures": failures,
    }
    if delayed:
        receipt["delayedThrough"] = delayed
    db.execute("INSERT OR IGNORE INTO paper_minute_source_poll VALUES(?,?)",
               (started.isoformat(), json.dumps(receipt, separators=(",", ":"))))


def read(db, day):
    if not db.execute("""SELECT 1 FROM sqlite_master WHERE type='table'
                         AND name='paper_minute_source_poll'""").fetchone():
        return {}
    return {at: json.loads(payload) for at, payload in db.execute("""
        SELECT started,payload FROM paper_minute_source_poll WHERE started>=? AND started<?
        """, (day, day + "Z"))}


def summarize(receipts):
    rows = list(receipts)
    if not rows:
        return None
    outcomes = Counter()
    routes = defaultdict(Counter)
    delayed = {}
    for row in rows:
        outcomes.update(row["outcomes"])
        for route, events in row["routes"].items():
            routes[route].update(events)
        for route, stamp in row.get("delayedThrough", {}).items():
            delayed[route] = max(delayed.get(route, ""), stamp)
    return {
        "tracked": len(rows), "requested": sum(outcomes.values()), "outcomes": dict(outcomes),
        "routes": dict(routes),
        **({"delayedThrough": delayed} if delayed else {}),
        "maxStaleSeconds": max((r["maxStaleSeconds"] for r in rows if r["maxStaleSeconds"] is not None), default=None),
        "maxDurationMs": max((r["maxDurationMs"] for r in rows if r["maxDurationMs"] is not None), default=None),
    }


def decision(captured):
    """Count only the windows actually used. Legacy metadata can include excluded codes."""
    if captured is None:
        return None
    used = set(captured["windows"])
    sources = captured.get("sources") or {}
    quality = Counter(sources.get(code, {}).get("quality_status") for code in used)
    primary = quality[QualityStatus.FRESH_PRIMARY]
    standby = quality[QualityStatus.FRESH_FALLBACK]
    cached = quality[QualityStatus.STALE_FALLBACK]
    return {
        "expected": len(set(captured["universe"])), "used": len(used),
        "primary": primary, "standby": standby, "cached": cached,
        "unknown": len(used) - primary - standby - cached,
        "unusedCached": sum(code not in used and src.get("quality_status") == QualityStatus.STALE_FALLBACK
                            for code, src in sources.items()),
    }


def comparison(db, day, version):
    """Resolve the companion account independently, even when the baseline lacks a point."""
    if not version or version == 1:
        return None
    inputs = {}
    for at, payload in db.execute("""
        SELECT p.at,d.payload FROM paper_point p LEFT JOIN paper_decision_input d USING(id,at)
        WHERE p.id=? AND p.at>=? AND p.at<? ORDER BY p.at
        """, (version, day, day + "Z")):
        inputs[at[11:16]] = decision(json.loads(decompress(payload))) if payload else None
    return {"id": version, "inputs": inputs}
