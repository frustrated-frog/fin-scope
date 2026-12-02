"""Unadjusted first five minutes and closing prints for daily strategy research."""

from datetime import date, datetime, timedelta
import json
from os import replace
from tempfile import NamedTemporaryFile
from threading import Lock
from types import SimpleNamespace

from ..providers.baostock_minutes import BaostockMinuteHistoryProvider


def summarize(bars):
    days = {}
    for b in bars:
        t = b.ended_at
        if (t.hour, t.minute) not in ((9, 35), (15, 0)):
            continue
        day = days.setdefault(str(t.date()), {})
        if t.hour == 15:
            day["close"] = b.close
        elif b.volume is not None and b.volume > 0 and b.amount > 0:
            day["first"] = {k: getattr(b, k) for k in ("open", "high", "low", "close", "volume")}
    return days


class RawTape:
    def __init__(self, root, start, end):
        self.directory = root / "alpha-raw-open"
        self.directory.mkdir(exist_ok=True)
        self.start = date.fromisoformat(start)
        self.end = datetime.fromisoformat(end + "T15:00")
        self.memo = {}
        self.errors = {}
        self.locks = [Lock() for _ in range(127)]

    def load(self, code):
        with self.locks[int(code) % len(self.locks)]:
            return self._load(code)

    def _load(self, code):
        if code in self.memo:
            return self.memo[code]
        path = self.directory / f"{code}-{self.start}-{self.end.date()}.json"
        if path.exists():
            days = json.loads(path.read_bytes())
        else:
            if len(self.errors) >= 40:
                raise RuntimeError("分钟源累计失败 40 只，本次停止，恢复后可用已下载缓存重跑")
            key = code + (".SH" if code.startswith("6") else ".SZ")
            try:
                provider = BaostockMinuteHistoryProvider()
                try:
                    bars = provider.fetch(key, self.end, start=self.start)
                except Exception:
                    # Retry smaller transfers. Do not cache a partial response as complete.
                    bars = []
                    left = self.start
                    while left <= self.end.date():
                        right = min(left + timedelta(days=20), self.end.date())
                        try:
                            bars.extend(
                                provider.fetch(key, datetime.combine(right, self.end.time()), start=left)
                            )
                        except Exception as split_error:
                            if getattr(split_error, "error_type", None) != "NO_HISTORY":
                                raise
                        left = right + timedelta(days=1)
            except Exception as exc:
                self.errors[code] = type(exc).__name__
                self.memo[code] = {}
                return {}
            days = summarize(bars)
            with NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as tmp:
                json.dump(days, tmp, allow_nan=False)
            replace(tmp.name, path)
        self.memo[code] = days
        return days

    def close(self, code, day):
        return self.load(code).get(day, {}).get("close")

    def first(self, code, day):
        data = self.load(code).get(day, {}).get("first")
        return SimpleNamespace(**data) if data else None
