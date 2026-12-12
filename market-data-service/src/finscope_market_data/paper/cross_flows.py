"""Dated daily-flow backfills for historical research only. Never feed the live account."""
import asyncio
from datetime import date, datetime
from math import isfinite

from ..models import DataCapability, StockSymbol
from ..providers.base import ProviderError
from ..providers.http import ProviderHttpClient
from ..providers.sina import SinaCapitalFlowProvider
from ..research_panel import stock_key
from .alpha_daily import get, save
from .engine import SHANGHAI


def observation_values(data, symbol, end):
    values, conflicts = {}, set()
    for point in data.daily_points:
        value = point.main_net_inflow
        if point.symbol != symbol or point.observed_at.tzinfo is None or value is None or not isfinite(value):
            continue
        day = point.observed_at.astimezone(SHANGHAI).date().isoformat()
        if day > end:
            continue
        if day in values and values[day] != value:
            conflicts.add(day)
        values[day] = value
    return {d: v for d, v in values.items() if d not in conflicts}


async def backfill(root, sessions, end):
    end = date.fromisoformat(end).isoformat()
    codes = sorted({code for session in sessions.values() for code in session["ready"]})
    directory = root / "strategy-trials" / "daily-flow" / end
    directory.mkdir(parents=True, exist_ok=True)
    provider = SinaCapitalFlowProvider(http=ProviderHttpClient(timeout_seconds=7, minimum_interval_seconds=.25))
    limits = asyncio.Semaphore(3)
    failures = 0

    async def fetch(code):
        nonlocal failures
        key = stock_key(code)
        if not key or (directory / (code + ".json")).exists():
            return
        async with limits:
            if failures >= 12:
                return
            symbol = StockSymbol(market=key[:2], code=code)
            try:
                data = await provider.fetch(DataCapability.CAPITAL_FLOW, symbol, limit=250)
            except (OSError, ProviderError, TimeoutError):
                failures += 1
                return
            values = observation_values(data, symbol, end)
            if values:
                save(directory / (code + ".json"), dict(source=provider.provider_code, code=code,
                     through=end, retrievedAt=datetime.now(SHANGHAI).isoformat(), values=values))
            else:
                failures += 1

    try:
        await asyncio.gather(*(fetch(c) for c in codes))
    finally:
        await provider.http.aclose()
    return dict(requested=len(codes), available=sum((directory / (c + ".json")).exists() for c in codes))


def lagged(root, sessions, end, days):
    """Use the prior observed trading session only. A later vintage is explicitly a reconstruction."""
    from ..forecast.trading_calendar import consecutive_observed_sessions

    end = date.fromisoformat(end).isoformat()
    prior = {d: p for p, d in zip(days, days[1:]) if consecutive_observed_sessions(
        date.fromisoformat(p), date.fromisoformat(d))}
    codes = {code for session in sessions.values() for code in session["ready"]}
    observations = {}
    for code in codes:
        if not stock_key(code):
            continue
        archive = get(root / "strategy-trials" / "daily-flow" / end / (code + ".json"))
        if archive and archive["through"] == end and archive["code"] == code:
            for day, prev in prior.items():
                value = archive["values"].get(prev)
                if value is not None and isfinite(value):
                    observations[day, code] = (prev, value)
    return observations
