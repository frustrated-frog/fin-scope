"""Live-only opening quotes shared by frozen research accounts."""
import asyncio
import logging
from datetime import timedelta

from ..models import StockSymbol
from ..providers.tencent_minutes import TencentMinuteBarProvider

log = logging.getLogger(__name__)


def opening_window(now):
    return now.hour == 9 and 35 <= now.minute < 40


def ready_to_match(codes, bars, now, stamp):
    return (
        stamp.date() == now.date() and opening_window(stamp)
        and (codes <= bars.keys() or (stamp.minute, stamp.second) >= (39, 30))
    )


def record_attempts(plan, attempts):
    if not attempts:
        return False
    saved = plan.setdefault("openingQuoteAttempts", {})
    changed = False
    for code, entries in attempts.items():
        previous = saved.get(code, [])
        merged = {(r["requestedAt"], r["host"]): r for r in (*previous, *entries)}
        latest = sorted(merged.values(), key=lambda r: r["requestedAt"])[-40:]
        if latest != previous:
            saved[code] = latest
            changed = True
    return changed


class OpeningFeed:
    def __init__(self, router):
        self.router = router
        self.day = None
        self.quotes = {}
        self.attempts = {}
        self.locks = {}

    async def collect(self, codes, now, clock):
        target = now.replace(hour=9, minute=35, second=0, microsecond=0)
        deadline = target + timedelta(minutes=5)
        if not opening_window(now) or not target + timedelta(seconds=3) <= clock() < deadline:
            return {}, {}
        if self.day != now.date():
            self.day = now.date()
            self.quotes.clear()
            self.attempts.clear()
            self.locks.clear()
        provider = next((p for p in self.router().providers if isinstance(p, TencentMinuteBarProvider)), None)
        if provider is None:
            log.warning("opening quote source unavailable for %s", self.day)
            return {}, {}

        async def retrieve(code):
            async with self.locks.setdefault(code, asyncio.Lock()):
                if code in self.quotes:
                    return
                symbol = StockSymbol(market="SH" if code.startswith("6") else "SZ", code=code)
                bar, attempts = await provider.opening_bar(symbol, target, deadline - timedelta(seconds=10), clock)
                if attempts:
                    self.attempts.setdefault(code, []).extend(attempts)
                    for attempt in attempts:
                        log.info("opening quote %s %s %s", code, target.isoformat(), attempt)
                if bar is not None:
                    self.quotes[code] = bar

        await asyncio.gather(*(retrieve(code) for code in sorted(codes)))
        return ({c: self.quotes[c] for c in codes if c in self.quotes},
                {c: self.attempts[c][-40:] for c in codes if c in self.attempts})


def attach_quote_audit(events, quotes, attempts):
    for event in events:
        code = event["code"]
        trace = attempts.get(code, [])
        if trace:
            event["openingQuotes"] = trace
        if code not in quotes and event.get("reason") in ("缺少可信首根分钟线", "缺少可信开盘成交量"):
            event["reason"] = trace[-1]["result"] if trace else "撮合窗口内未取得开盘行情"
