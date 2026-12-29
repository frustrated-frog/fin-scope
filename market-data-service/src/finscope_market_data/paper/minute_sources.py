"""Source receipts for shared minute polls, separate from committed account inputs."""
import json
import logging
import zlib
from collections import Counter, defaultdict
from datetime import datetime
from math import ceil, isfinite

from ..models import QualityStatus
from .engine import SHANGHAI

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_minute_source_poll (
    started TEXT PRIMARY KEY REFERENCES paper_minute_poll(started),
    payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE TABLE IF NOT EXISTS paper_minute_close_input (
    id INTEGER NOT NULL, at TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY(id,at), FOREIGN KEY(id,at) REFERENCES paper_point(id,at));
"""

_ROUTES = {"TENCENT_MINUTE_PRIMARY": "primary", "TENCENT_MINUTE_STANDBY": "standby"}
_SKIPPED = {"CIRCUIT_OPEN", "LOCAL_QUEUE_TIMEOUT", "REQUEST_BUDGET_EXCEEDED"}
_FRESH = (QualityStatus.FRESH_PRIMARY, QualityStatus.FRESH_FALLBACK)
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
    if quality in _FRESH:
        return QualityStatus(quality).value
    return "UNVERIFIED_SOURCE"


def record(db, started, codes, data, pending, current):
    """One outcome per subscription. An instrument can have more than one route event."""
    outcomes = Counter()
    routes = defaultdict(Counter)
    timings = defaultdict(list)
    passed = defaultdict(list)
    failures = defaultdict(list)
    delayed = {}
    max_age = None
    max_ms = None
    for code in sorted(codes):
        window = data.get(code)
        outcome = _outcome(window, code in pending, code in current)
        outcomes[outcome] += 1
        if outcome in _FRESH:
            passed[outcome].append(code)
        age = getattr(window, "stale_age_seconds", None)
        if outcome == "STALE_FALLBACK" and age is not None:
            max_age = max(age, max_age or 0)
        for route, result, ms, latest in getattr(window, "route_trace", ()):
            routes[route][result] += 1
            if latest is not None:
                delayed[route] = max(delayed.get(route, ""), latest.astimezone(SHANGHAI).isoformat())
            if result not in _SKIPPED:
                timings[route].append(ms)
                max_ms = max(ms, max_ms or 0)
            if result != "OK":
                failures[route + "/" + result].append(code)
    receipt = {
        "version": 2, "outcomes": outcomes, "routes": routes, "maxStaleSeconds": max_age,
        "timings": timings, "passed": passed,
        "maxDurationMs": max_ms, "failures": failures,
    }
    if delayed:
        receipt["delayedThrough"] = delayed
    db.execute("INSERT OR IGNORE INTO paper_minute_source_poll VALUES(?,?)",
               (started.isoformat(), json.dumps(receipt, separators=(",", ":"))))


def _nonnegative(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _counts(counts):
    return isinstance(counts, dict) and all(type(n) is int and n >= 0 for n in counts.values())


def decode_receipts(rows):
    """An unreadable receipt leaves its poll in the denominator, without poisoning the whole day."""
    result = {}
    for at, raw in rows:
        try:
            row = json.loads(raw)
            if (not isinstance(row, dict) or not _counts(row.get("outcomes"))
                    or not isinstance(row.get("routes"), dict) or not all(_counts(r) for r in row["routes"].values())
                    or not isinstance(row.get("timings", {}), dict)
                    or any(not isinstance(seq, list) or not all(map(_nonnegative, seq))
                           for seq in row.get("timings", {}).values())
                    or not isinstance(row.get("delayedThrough", {}), dict)
                    or any(not timestamp(t) for t in row.get("delayedThrough", {}).values())
                    or any(row.get(k) is not None and not _nonnegative(row[k])
                           for k in ("maxDurationMs", "maxStaleSeconds"))):
                continue
            result[at] = row
        except (TypeError, ValueError, OverflowError):
            continue
    return result


def passed(batch, receipt):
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


def fully_covered(db, close, now):
    """A partial fill of the quote batch can still need a recovery poll after account settlement."""
    at = close.isoformat()
    row = db.execute("""SELECT p.started,p.requested,s.current_quotes AS current,r.payload
        FROM paper_minute_poll p JOIN paper_minute_poll_stage s USING(started)
        JOIN paper_minute_source_poll r USING(started)
        WHERE p.started=(SELECT max(started) FROM paper_minute_poll WHERE started>=? AND started<?)
        AND p.phase='COMPLETE' AND p.latest_bar=? AND p.timed_out=0 AND p.received=p.requested
        AND s.phase='EVALUATING' AND s.current_quotes=p.requested""", (at, now.isoformat(), at)).fetchone()
    if not row:
        return False
    receipt = decode_receipts([(row["started"], row["payload"])]).get(row["started"])
    return passed(row, receipt) is not None


def read(db, day):
    if not db.execute("""SELECT 1 FROM sqlite_master WHERE type='table'
                         AND name='paper_minute_source_poll'""").fetchone():
        return {}
    return decode_receipts(db.execute("""
        SELECT started,payload FROM paper_minute_source_poll WHERE started>=? AND started<?
        """, (day, day + "Z")))


def complete_timings(receipt):
    timings = receipt.get("timings", {})
    return (timings.keys() <= receipt["routes"].keys()
            and all(len(timings.get(route, ())) == sum(n for reason, n in events.items() if reason not in _SKIPPED)
                    for route, events in receipt["routes"].items()))


def _route_stats(events, durations):
    """Nearest ranks over individual route attempts, including wait time before provider entry."""
    skipped = sum(events[k] for k in _SKIPPED)
    samples = sorted(durations)
    n = len(samples)
    return {
        "attempts": sum(events.values()) - skipped, "ok": events["OK"], "skipped": skipped,
        "samples": n, "p50Ms": samples[ceil(n * .5) - 1] if n else None,
        "p95Ms": samples[ceil(n * .95) - 1] if n else None, "maxMs": samples[-1] if n else None,
    }


def summarize(receipts):
    rows = list(receipts)
    if not rows:
        return None
    outcomes = Counter()
    routes = defaultdict(Counter)
    durations = defaultdict(list)
    delayed = {}
    for row in rows:
        outcomes.update(row["outcomes"])
        for route, events in row["routes"].items():
            routes[route].update(events)
            durations[route].extend(row.get("timings", {}).get(route, ()))
        for route, stamp in row.get("delayedThrough", {}).items():
            delayed[route] = max(delayed.get(route, ""), stamp)
    return {
        "tracked": len(rows), "requested": sum(outcomes.values()), "outcomes": dict(outcomes),
        "routes": dict(routes),
        "routeStats": {route: _route_stats(events, durations[route]) for route, events in routes.items()},
        **({"delayedThrough": delayed} if delayed else {}),
        "maxStaleSeconds": max((r["maxStaleSeconds"] for r in rows if r.get("maxStaleSeconds") is not None), default=None),
        "maxDurationMs": max((r["maxDurationMs"] for r in rows if r.get("maxDurationMs") is not None), default=None),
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


def timestamp(value):
    """An absent or timezone-free timestamp is not evidence for comparing two clocks."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def decode_snapshot(payload):
    body = json.loads(zlib.decompress(payload))
    if (not isinstance(body, dict) or body.get("version") != 1
            or not isinstance(body.get("windows"), dict) or not isinstance(body.get("universe"), list)
            or not all(isinstance(code, str) for code in body["universe"])):
        raise ValueError("无法核对策略输入快照")
    sources = body.get("sources")
    if not isinstance(sources, dict):
        sources = {}
    body["sources"] = {code: src for code, src in sources.items()
                       if isinstance(src, dict) and isinstance(src.get("quality_status"), str)}
    return body


def archives(db, day, version):
    """Keep a point even if its input was not archived or can no longer be read."""
    inputs = {}
    for at, payload in db.execute("""
        SELECT p.at,d.payload FROM paper_point p LEFT JOIN paper_decision_input d USING(id,at)
        WHERE p.id=? AND p.at>=? AND p.at<? ORDER BY p.at
        """, (version, day, day + "Z")):
        inputs[at] = None
        if payload is not None:
            try:
                inputs[at] = decode_snapshot(payload)
            except (ValueError, zlib.error, TypeError):
                logging.getLogger(__name__).warning("Unreadable decision input for account %s at %s", version, at)
    return inputs


def comparison(db, day, version, *, snapshots=None):
    """Resolve the companion account independently, even when the baseline lacks a point."""
    if not version or version == 1:
        return None
    if snapshots is None:
        snapshots = archives(db, day, version)
    return {"id": version, "inputs": {at[11:16]: decision(snapshot) for at, snapshot in snapshots.items()}}
