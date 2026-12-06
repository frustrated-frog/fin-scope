"""Read-only comparison of measured minutes and the isolated overnight archive."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from math import isclose
import sqlite3
from statistics import median

from .engine import INTERVAL, SHANGHAI


def session(at):
    return at.date(), at.hour < 12


def compare(db, panel, points):
    fields = ("open", "high", "low", "close")
    ratios, prices, volumes = [], [], []
    offsets = {n: Counter(compared=0, samePrices=0, sameVolumes=0) for n in (-1, 0, 1)}
    sources = Counter()
    range_checks = Counter(compared=0, archive=0, measured=0)
    known = set((code, datetime.fromisoformat(point["at"])) for point in points
                for code, value in point["scores"].items() if value is not None)
    first, last = points[0]["at"][:19], points[-1]["at"][:19]
    for code, bars in panel.items():
        symbol = code + (".SH" if code.startswith("6") else ".SZ")
        archived = {}
        for table, source in (("overnight_historical_minute", "历史导入"), ("overnight_minute", "实时留存")):
            for timestamp, payload in db.execute(f"""SELECT ended_at,payload FROM {table}
                WHERE code=? AND ended_at BETWEEN ? AND ?""", (symbol, first[:10], last[:10]+"T23:59:59")):
                at = datetime.fromisoformat(timestamp)
                at = at.astimezone(SHANGHAI) if at.tzinfo is not None else at.replace(tzinfo=SHANGHAI)
                row = json.loads(payload)
                if row.get("volume") is not None and row.get("close", 0.) > 0:
                    archived[at] = (row, source)
        for bar in bars:
            at = bar.observed_at
            if (code, at) not in known:
                continue
            for n, row_counts in offsets.items():
                shifted = at + n*INTERVAL
                if session(shifted) != session(at) or shifted not in archived:
                    continue
                other, source = archived[shifted]
                row_counts["compared"] += 1
                row_counts["samePrices"] += all(getattr(bar, k) == other[k] for k in fields)
                row_counts["sameVolumes"] += bar.volume == other["volume"]
                if n:
                    continue
                sources[source] += 1
                if bar.close != other["close"]:
                    prices.append(abs(bar.close - other["close"]))
                if bar.volume != other["volume"]:
                    volumes.append(abs(bar.volume - other["volume"]) / max(bar.volume, other["volume"]))
                    if bar.volume > 0 and other["volume"] > 0:
                        ratios.append(bar.volume / other["volume"])
                amount = other.get("amount")
                if amount and other["volume"] and bar.volume:
                    range_checks["compared"] += 1
                    range_checks["archive"] += other["low"]-.005 <= amount/other["volume"] <= other["high"]+.005
                    range_checks["measured"] += bar.low-.005 <= amount/bar.volume <= bar.high+.005
    return dict(overlap=offsets[0]["compared"], differentClose=len(prices), differentVolume=len(volumes),
                medianPriceDifference=median(prices) if prices else None, closeWithinCent=sum(d <= .01000001 for d in prices),
                medianRelativeVolumeDifference=median(volumes) if volumes else None,
                volumeBeyondTenPercent=sum(v > .10 for v in volumes),
                volumeNearHundredfold=sum(any(isclose(r, x, rel_tol=.01) for x in (100, .01)) for r in ratios),
                offsets={str(n*5): dict(counts) for n, counts in offsets.items()}, archiveSources=dict(sources),
                amountRangeCheck=dict(range_checks))


def study(root, panel, points):
    archive = root / "overnight-research.db"
    if not archive.is_file():
        return dict(status="缺少隔夜研究库")
    with closing(sqlite3.connect(archive.resolve().as_uri()+"?mode=ro", uri=True, timeout=10)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"overnight_historical_minute", "overnight_minute"} <= tables:
            return dict(status="隔夜库缺少分钟行情表")
        return dict(status="已比较", **compare(db, panel, points))
