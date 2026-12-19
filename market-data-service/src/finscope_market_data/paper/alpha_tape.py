"""Unadjusted first five minutes and closing prints for daily strategy research."""

from datetime import date, datetime, timedelta
import json
from os import replace
from tempfile import NamedTemporaryFile
from threading import Lock
from types import SimpleNamespace

from ..providers.base import ProviderError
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
            # Reuse adjacent study/forward intervals, including previously verified no-trade days.
            windows = []
            for file in self.directory.glob(code + "-????-??-??-????-??-??.json"):
                left = max(self.start, date.fromisoformat(file.name[7:17]))
                right = min(self.end.date(), date.fromisoformat(file.name[18:28]))
                if left <= right:
                    windows.append((left, right, file))
            cursor = self.start
            days = {}
            try:
                for left, right, file in sorted(windows):
                    if right < cursor:
                        continue
                    if cursor < left:
                        days.update(self.fetch_days(key, cursor, left - timedelta(days=1)))
                    days.update(
                        {
                            k: v
                            for k, v in json.loads(file.read_bytes()).items()
                            if str(max(cursor, left)) <= k <= str(right)
                        }
                    )
                    cursor = right + timedelta(days=1)
                if cursor <= self.end.date():
                    days.update(self.fetch_days(key, cursor, self.end.date()))
            except ProviderError as exc:
                self.errors[code] = exc.error_type
                self.memo[code] = {}
                return {}
            with NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as tmp:
                json.dump(days, tmp, allow_nan=False)
            replace(tmp.name, path)
        self.memo[code] = days
        return days

    def fetch_days(self, key, left, right):
        provider = BaostockMinuteHistoryProvider()

        def query(a, b):
            try:
                return provider.fetch(key, datetime.combine(b, self.end.time()), start=a)
            except ProviderError as exc:
                if exc.error_type == "NO_HISTORY":
                    return []
                raise

        try:
            return summarize(query(left, right))
        except ProviderError as exc:
            if not exc.retryable:
                raise
            # Smaller transfers tolerate intermittent SDK responses. Propagate unresolved gaps.
            rows = []
            while left <= right:
                end = min(left + timedelta(days=20), right)
                rows.extend(query(left, end))
                left = end + timedelta(days=1)
            return summarize(rows)

    def close(self, code, day):
        return self.load(code).get(day, {}).get("close")

    def first(self, code, day):
        data = self.load(code).get(day, {}).get("first")
        return SimpleNamespace(**data) if data else None
