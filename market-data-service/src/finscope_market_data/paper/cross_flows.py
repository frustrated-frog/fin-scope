"""Keep retrospective daily-flow reconstructions separate from prospective, dated captures."""
import asyncio
from datetime import date, datetime
from math import isfinite

from ..forecast.trading_calendar import consecutive_observed_sessions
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


async def backfill(root, sessions, end, *, prospective=False):
    end = date.fromisoformat(end).isoformat()
    codes = sorted({code for session in sessions.values() for code in session["ready"]})
    folder = "prospective-flow" if prospective else "daily-flow"
    directory = root / "strategy-trials" / folder / end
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
                data = await provider.fetch(DataCapability.CAPITAL_FLOW, symbol, limit=10 if prospective else 250)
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


def attach_prior(root, frames, sessions, end, *, live_cutoff=None, length=3, recorded_before=None):
    """Join a complete prior trading-session window to each screened row, never today's flow."""
    if length not in (3, 6):
        raise ValueError("资金流窗口仅支持三个或六个交易日")
    if recorded_before is not None and (live_cutoff is not None or recorded_before.tzinfo is None):
        raise ValueError("历史资金流复验需要独立、带时区的原研究登记时间")
    folder = "prospective-flow" if live_cutoff is not None else "daily-flow"
    directory = root / "strategy-trials" / folder / date.fromisoformat(end).isoformat()
    observations = {}
    codes = {c for rows in frames.values() for c in rows}
    for code in sorted(codes):
        if not stock_key(code):
            continue
        item = get(directory / f"{code}.json")
        if (not item or item["through"] != end or item["code"] != code
                or item["source"] != SinaCapitalFlowProvider.provider_code):
            continue
        if live_cutoff is not None:
            retrieved = datetime.fromisoformat(item["retrievedAt"])
            if (not retrieved.tzinfo or retrieved > live_cutoff
                    or retrieved.astimezone(SHANGHAI).date().isoformat() < end):
                continue
        if recorded_before is not None:
            # Historical flows are reconstructed. A late backfill cannot replace a gap in the parent.
            try:
                retrieved = datetime.fromisoformat(item["retrievedAt"])
            except (KeyError, TypeError, ValueError):
                continue
            if not retrieved.tzinfo or retrieved > recorded_before:
                continue
        observations[code] = item["values"]
    index = {day: i for i, day in enumerate(sessions)}
    coverage = {}
    for day, rows in frames.items():
        i = index.get(day, -1)
        window = sessions[i - length:i + 1] if i >= length else []
        valid = len(window) == length + 1 and all(consecutive_observed_sessions(
            date.fromisoformat(a), date.fromisoformat(b)) for a, b in zip(window, window[1:]))
        count = 0
        for code, row in rows.items():
            values = [observations.get(code, {}).get(d) for d in window[:-1]]
            complete = valid and all(type(v) in (float, int) and isfinite(v) for v in values)
            rows[code] = dict(row, prior_flows=values if complete else None)
            count += int(complete)
        coverage[day] = dict(complete=count, screened=len(rows), dates=window[:-1] if valid else [])
    return coverage


def usable(coverage):
    """A missing feed must not become a sell-all signal on either side of the comparison."""
    return coverage["screened"] > 0 and coverage["complete"] >= .9 * coverage["screened"]


async def prospective(root, day, frame, sessions, clock, *, length=3):
    """One capture shared by both portfolios, with a bounded wait before retrying next cycle."""
    try:
        async with asyncio.timeout(75):
            await backfill(root, {day: {"ready": list(frame)}}, day, prospective=True)
    except (OSError, TimeoutError, ProviderError):
        pass
    return attach_prior(root, {day: frame}, sessions, day, live_cutoff=clock(), length=length)[day]
