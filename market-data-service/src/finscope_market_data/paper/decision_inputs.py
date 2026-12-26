"""Exact minute windows associated with committed deterministic paper decisions."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zlib import compress, decompress

from ..models import QualityStatus
from . import minute_sources
from .engine import INTERVAL, valid_bar
from .minute_poll import CLOSE_DELAY, POLL_INTERVAL_SECONDS

PARTIAL_WAIT = timedelta(seconds=45)
RECOVERY_WAIT = INTERVAL - timedelta(seconds=2 * POLL_INTERVAL_SECONDS)

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_decision_input (
    id INTEGER NOT NULL, at TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY(id,at), FOREIGN KEY(id,at) REFERENCES paper_point(id,at));
"""


class QuoteWindow(list):
    """Keep source evidence even when no prices may enter the current decision."""

    def __init__(self, rows, envelope, *, expected=None):
        self.blocked = None
        if expected is not None:
            rows = [bar for bar in rows if bar.observed_at <= expected]
            self.blocked = _rejection(rows, envelope, expected)
        self.observed = rows[-1].observed_at if rows else None
        self.route_trace = minute_sources.route_trace(envelope)
        if self.blocked in ("UNAVAILABLE", "STALE_FALLBACK"):
            # A real delayed response is better timing evidence than a cached label.
            self.observed = max((at for _, _, _, at in self.route_trace if at and at <= expected),
                                default=self.observed)
        self.stale_age_seconds = getattr(envelope, "stale_age_seconds", None)
        super().__init__(rows if self.blocked is None else [])
        self.source = {name: getattr(envelope, name, None) for name in ("source_code", "source_family", "quality_status")}
        self.source.update({name: value.isoformat()
                            for name in ("as_of", "retrieved_at") if (value := getattr(envelope, name, None)) is not None})
        if self.blocked:
            self.source["rejected"] = self.blocked


def account_results(data, pending, expected):
    """Preserve the reason for an absent price until the book applies its recovery wait."""
    failures = {code: "FETCH_ERROR" for code, result in data.items() if isinstance(result, BaseException)}
    failures.update(dict.fromkeys(pending, "TIMEOUT"))
    if not failures:
        return data
    # Keep the original poll results intact for route receipts, gap logging and other consumers.
    panel = data.copy()
    for code, reason in failures.items():
        missing = QuoteWindow([], SimpleNamespace(quality_status=QualityStatus.UNAVAILABLE), expected=expected)
        missing.source["failure"] = reason
        panel[code] = missing
    return panel


def _rejection(rows, envelope, expected):
    return window_rejection(
        getattr(envelope, "quality_status", None), getattr(envelope, "retrieved_at", None), expected,
        rows[-1].observed_at if rows else None, rows[-2].observed_at if len(rows) > 1 else None,
    )


def window_rejection(quality, received, expected, latest, previous):
    """Use the same source, receipt and close rules for live windows and archived inputs."""
    # A cached snapshot can already contain the label of a still-forming candle.
    # Its retrieval time may also have been replaced with the time of the fallback.
    if quality in (QualityStatus.STALE_FALLBACK, QualityStatus.UNAVAILABLE):
        return QualityStatus(quality).value
    if quality not in (QualityStatus.FRESH_PRIMARY, QualityStatus.FRESH_FALLBACK):
        return "UNVERIFIED_SOURCE"
    if not received or received.tzinfo is None or not CLOSE_DELAY <= received - expected <= INTERVAL:
        return "OUTSIDE_WINDOW"
    if latest is None:
        return "NO_CLOSED_BAR"
    if latest != expected:
        return "LATE_BAR"
    if previous == expected:
        return "DUPLICATE_BAR"
    return None


def waiting_for_recovery(windows, end, seen):
    """Give a degraded feed time to recover, leaving two poll intervals for a partial mark."""
    if seen - end >= RECOVERY_WAIT:
        return False
    return any(
        isinstance(window, QuoteWindow) and window.blocked in ("STALE_FALLBACK", "UNAVAILABLE")
        for window in windows
    )


def encode(histories, universe, seen, ready, *, sources=None):
    windows = {
        code: [[b.observed_at.isoformat(), b.open, b.high, b.low, b.close, b.volume,
                bool(getattr(b, "estimated_volume", False))] for b in bars]
        for code, bars in histories.items()
    }
    body = dict(version=1, universe=universe, seen=seen.isoformat(), ready=ready.isoformat(), windows=windows,
                sources=sources or {})
    return compress(json.dumps(body, allow_nan=False, separators=(",", ":")).encode(), level=1)


def encode_close(histories, universe, panel, seen, checked):
    """Python accounts need the accepted close and its predecessor, never a truncated replay archive."""
    sources = {code: window.source for code, window in panel.items()
               if code in universe and isinstance(window, QuoteWindow)}
    return encode({code: bars[-2:] for code, bars in histories.items()}, sorted(universe), seen, checked,
                  sources=sources)


def _bars(window):
    return [SimpleNamespace(observed_at=datetime.fromisoformat(at), open=o, high=h, low=l,
                            close=c, volume=v, estimated_volume=estimated)
            for at, o, h, l, c, v, estimated in window]


def review_window(window):
    """A damaged archived price must not become a mark or a hypothetical trade in a report."""
    if not isinstance(window, list) or not window:
        return None
    try:
        bars = _bars(window)
        for bar in bars:
            bar.frequency_minutes = 5  # fixed by the decision input format
            terms = (bar.open, bar.high, bar.low, bar.close, bar.volume)
            if (any(isinstance(value, bool) for value in terms)
                    or not valid_bar(bar) or not isinstance(bar.estimated_volume, bool)):
                return None
        return bars
    except (TypeError, ValueError, OverflowError):
        return None


def decode(payload):
    body = json.loads(decompress(payload))
    if body["version"] != 1:
        raise ValueError("未知策略输入快照版本")
    histories = {code: _bars(window) for code, window in body["windows"].items()}
    return histories, datetime.fromisoformat(body["ready"]), body["universe"]


def read(db, version, first, last):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_decision_input'").fetchone():
        return {}
    return {at: decode(payload) for at, payload in db.execute("""SELECT at,payload FROM paper_decision_input
        WHERE id=? AND at BETWEEN ? AND ? ORDER BY at""", (version, first, last))}
