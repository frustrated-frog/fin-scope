"""Exact minute windows associated with committed deterministic paper decisions."""
from datetime import datetime
import json
from types import SimpleNamespace
from zlib import compress, decompress


SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_decision_input (
    id INTEGER NOT NULL, at TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY(id,at), FOREIGN KEY(id,at) REFERENCES paper_point(id,at));
"""


class QuoteWindow(list):
    def __init__(self, rows, envelope):
        super().__init__(rows)
        self.source = {name: getattr(envelope, name, None) for name in ("source_code", "source_family", "quality_status")}
        self.source.update({name: value.isoformat()
                            for name in ("as_of", "retrieved_at") if (value := getattr(envelope, name, None)) is not None})


def encode(histories, universe, seen, ready, *, sources=None):
    windows = {
        code: [[b.observed_at.isoformat(), b.open, b.high, b.low, b.close, b.volume,
                bool(getattr(b, "estimated_volume", False))] for b in bars]
        for code, bars in histories.items()
    }
    body = dict(version=1, universe=universe, seen=seen.isoformat(), ready=ready.isoformat(), windows=windows,
                sources=sources or {})
    return compress(json.dumps(body, allow_nan=False, separators=(",", ":")).encode(), level=1)


def decode(payload):
    body = json.loads(decompress(payload))
    if body["version"] != 1:
        raise ValueError("未知策略输入快照版本")
    histories = {code: [SimpleNamespace(observed_at=datetime.fromisoformat(at), open=o, high=h, low=l,
                                       close=c, volume=v, estimated_volume=estimated)
                        for at, o, h, l, c, v, estimated in window]
                 for code, window in body["windows"].items()}
    return histories, datetime.fromisoformat(body["ready"]), body["universe"]


def read(db, version, first, last):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_decision_input'").fetchone():
        return {}
    return {at: decode(payload) for at, payload in db.execute("""SELECT at,payload FROM paper_decision_input
        WHERE id=? AND at BETWEEN ? AND ? ORDER BY at""", (version, first, last))}
