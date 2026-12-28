"""Fill gaps in daily prices using the union of dated research memberships, including former members."""
import asyncio
from contextlib import closing
from functools import lru_cache
from datetime import date, datetime, timedelta
import logging
import sqlite3

from .forecast.trading_calendar import previous_session
from .models import DataCapability, StockSymbol
from .research_archive import DB_NAME
from .research_panel import stock_key
from .risk_factors import SHANGHAI

LOG = logging.getLogger(__name__)
HISTORY_DAYS = 183


@lru_cache(maxsize=1024)
def required_days(first, last):
    day = date.fromisoformat(last)
    start = date.fromisoformat(first)
    required = set()
    while day and day >= start:
        required.add(str(day))
        day = previous_session(day)
    # Sixty prior closes allow a 60-session feature on the first member day.
    for _ in range(60):
        if not day:
            break
        required.add(str(day))
        day = previous_session(day)
    return required


def gaps(root, store, end, today, limit):
    path = root / DB_NAME
    if not path.exists():
        return []
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS price_backfill(code TEXT PRIMARY KEY, attempted TEXT)")
        attempts = dict(db.execute("SELECT code,attempted FROM price_backfill"))
        spans = list(db.execute("SELECT code,min(day),max(day) FROM valuation WHERE day BETWEEN ? AND ? GROUP BY code",
                                (str(end-timedelta(days=HISTORY_DAYS)), str(end))))
    symbols = set(store.daily_bar_symbols())
    jobs = []
    for code, first, last in spans:
        symbol = stock_key(code)
        if symbol and attempts.get(code, '') < str(today):
            jobs.append((symbol in symbols, attempts.get(code,''), code, first, last))
    # Old attempts rotate behind untouched names; first collect missing securities.
    candidates = []
    for present, _, code, first, last in sorted(jobs):
        symbol = stock_key(code)
        if present:
            bars = store.daily_history_as_of(symbol, last, 250)
            usable = {b.trade_date for b in bars if b.adjustment == "QFQ" and b.is_complete and b.volume > 0}
            if required_days(first,last) <= usable:
                continue
        candidates.append(code)
        if len(candidates) >= limit:
            break
    return candidates


def _claim(root, code, today):
    with closing(sqlite3.connect(root / DB_NAME, timeout=10)) as db, db:
        claim = db.execute("""INSERT INTO price_backfill VALUES(?,?) ON CONFLICT(code) DO UPDATE SET
                     attempted=excluded.attempted WHERE attempted<excluded.attempted""", (code, str(today)))
        return claim.rowcount == 1


async def batch(root, router, end, today, limit=24):
    store = router.snapshots
    codes = await asyncio.to_thread(gaps, root, store, end, today, limit)
    completed = 0
    for code in codes:
        if not await asyncio.to_thread(_claim, root, code, today):
            continue
        symbol = StockSymbol(market=stock_key(code)[:2],code=code)
        n = await asyncio.to_thread(store.daily_bar_count, symbol)
        result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=max(320,n),
                                    minimum_history_count=n, require_adjusted=True, force_refresh=True)
        if result.data and result.quality_status.value.startswith('FRESH') and all(b.adjustment == "QFQ" for b in result.data):
            completed += 1
    return len(codes), completed


async def maintain(root, router, stop):
    delay = 30
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(),timeout=delay)
            return
        except asyncio.TimeoutError:
            pass
        now = datetime.now(SHANGHAI)
        end = previous_session(now.date()+timedelta(days=1) if now.hour>=18 else now.date())
        try:
            attempted, _ = await batch(root,router,end,now.date()) if end else (0,0)
            delay = 60 if attempted else 3600
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            LOG.exception("Daily research history batch interrupted")
            delay = 300
