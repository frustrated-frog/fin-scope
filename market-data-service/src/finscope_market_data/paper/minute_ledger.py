"""Cross-reference problematic inputs with positions and recorded same-stock events."""
from collections import defaultdict

from ..models import QualityStatus
from .engine import SHANGHAI
from .minute_sources import timestamp


def _event(event):
    detail = {"side": event["side"], "action": event["action"]}
    if event["action"] == "未成交":
        detail["reason"] = event.get("reason")
    if event["action"] == "成交":
        detail.update(quantity=event.get("quantity"), price=event.get("price"))
    return detail


def ledger(points, now):
    """Join only a unique subsequent settlement on the same book, day, code, side and order time."""
    result = {}
    orders = defaultdict(list)
    outcomes = defaultdict(list)
    for point in points:
        at = timestamp(point["at"])
        if not at or at > now:
            continue
        events = defaultdict(list)
        result[point["at"]] = {"holdings": point.get("holdings"), "values": point.get("positionValues"),
                               "events": events}
        for event in point.get("events", ()):
            if event.get("action") not in ("信号", "成交", "未成交") or event.get("side") not in ("BUY", "SELL"):
                continue
            code = event.get("code")
            detail = _event(event)
            events[code].append(detail)
            available = timestamp(event.get("available"))
            if not available:
                continue
            detail["availableAt"] = available.astimezone(SHANGHAI).isoformat()
            key = (at.astimezone(SHANGHAI).date(), code, event["side"], available)
            if event["action"] == "信号":
                orders[key].append((at, detail))
            else:
                outcomes[key].append((at, detail))
    for key, signals in orders.items():
        matches = outcomes.get(key, ())
        if len(signals) == len(matches) == 1:
            issued, signal = signals[0]
            at, resolution = matches[0]
            available = key[-1]
            if at > issued and issued <= available <= at:
                signal["resolution"] = {"at": at.astimezone(SHANGHAI).isoformat(), **resolution}
    return result


def missing_reason(source):
    if source.get("failure") in ("TIMEOUT", "FETCH_ERROR"):
        return source["failure"]
    if source.get("quality_status") in (QualityStatus.STALE_FALLBACK, QualityStatus.UNAVAILABLE):
        return source["quality_status"]
    if source.get("rejected") in ("LATE_BAR", "OUTSIDE_WINDOW", "DUPLICATE_BAR", "NO_CLOSED_BAR"):
        return source["rejected"]
    return "MISSING_WINDOW"


def stock(point, code, source, reason, *, used, label=None):
    """Holdings are the book's marks at that point, never reconstructed from a later price."""
    holdings, values = point.get("holdings"), point.get("values")
    received = timestamp(source.get("retrieved_at"))
    if not used:
        label = timestamp(source.get("as_of"))
    return {
        "code": code, "used": used, "reason": reason,
        "labelAt": label.astimezone(SHANGHAI).isoformat() if label else None,
        "receivedAt": received.astimezone(SHANGHAI).isoformat() if received else None,
        "shares": holdings.get(code, 0) if isinstance(holdings, dict) else None,
        "value": values.get(code) if isinstance(values, dict) else None,
        "events": point.get("events", {}).get(code, []),
    }
