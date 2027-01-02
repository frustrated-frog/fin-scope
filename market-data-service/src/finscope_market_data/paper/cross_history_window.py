"""Select and lock a longer window for independent full-market daily studies only."""

import sqlite3
from contextlib import closing
from datetime import date, timedelta

from ..forecast.trading_calendar import verified_through
from ..providers.base import ProviderError
from ..research_archive import DB_NAME
from ..research_calendar import FIRST, sessions
from ..research_panel import valid_bar
from ..risk_factors import BENCHMARK
from .cross_experiment_archive import digest

TARGET = 240
MINIMUM = 120
MIN_UNIVERSE = 3500
MIN_PRICE_SHARE = 0.90


class PendingWindow(ValueError):
    """A late close must not silently shorten a new study."""


def describe(days, holdout):
    return {
        "start": days[0],
        "developmentEnd": days[-holdout - 1],
        "holdoutStart": days[-holdout],
        "end": days[-1],
        "holdoutDays": holdout,
        "sessions": len(days),
        "calendarDigest": digest(days),
    }


def partitions(root, start, end):
    path = root / DB_NAME
    if not path.is_file():
        return set()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='partition_log'").fetchone():
            return set()
        rows = db.execute("""
            SELECT v.day FROM valuation v JOIN partition_log p ON p.day=v.day AND p.kind='valuation'
            WHERE v.day BETWEEN ? AND ? AND p.n>=?
            GROUP BY v.day, p.n HAVING count(*)=p.n
        """, (start, end, MIN_UNIVERSE))
        return {row[0] for row in rows}


def options(lab, request, first, last, cutoff):
    """Only contiguous, complete local sessions. Earlier evidence can require a shorter window."""
    if (not request.get("dailyPython") or request.get("researchDate") != last
            or last != str(cutoff.date()) or not lab.index_store
            or any(request.get(flag) for flag in (
                "personalStudy", "researchOnly", "dynamicParent", "revisionTrigger", "programs", "direction",
            ))):
        return []
    end = date.fromisoformat(last)
    start = max(date.fromisoformat(first), end - timedelta(days=400), FIRST)
    if end.year > verified_through() or start > end:
        return []
    days = list(sessions(start, end))[-TARGET:]
    if len(days) < MINIMUM or days[-1] != last:
        return []
    root = lab.path.parent
    cache = root / "paper-cross-daily-packages"
    if request.get("independentDaily"):
        from .cross_daily_execution import daily_packages

        # The last package is often not yet cached when the evening author starts.
        source = daily_packages(root)
        try:
            source.fetch(end)
        except ProviderError as exc:
            raise PendingWindow(f"{end} 盘后包尚未核验（{exc.error_type}）") from exc
    if not cache.is_dir():
        return []
    complete = partitions(root, days[0], last)
    if len(complete) < MINIMUM:
        return []
    index = lab.index_store.research_prices({BENCHMARK}, days[0], last).get(BENCHMARK, {})
    count = 0
    for day in reversed(days):
        package = cache / (day.replace("-", "") + ".zip")
        if day not in complete or not valid_bar(index.get(day), True):
            break
        try:
            ready = package.is_file() and package.stat().st_size > 0
        except OSError:
            ready = False
        if not ready:
            break
        count += 1
    lengths = (size for size in dict.fromkeys((count, 180, MINIMUM)) if MINIMUM <= size <= count)
    return [describe(days[-size:], size // 4) for size in lengths]


def verify(request, panel):
    window = request["dailyWindow"]
    days = panel.days
    if (not MINIMUM <= len(days) <= TARGET or window != describe(days, len(days) // 4)
            or request.get("researchStart") != days[0] or request.get("researchDate") != days[-1]
            or request["direction"]["pool"] != "MARKET_DAILY" or not request.get("portfolioAware")
            or request.get("personalStudy") or request.get("dynamicParent")):
        raise ValueError("独立日频研究与冻结的交易日、开发段或留出段不一致")
    for day in days:
        members = panel.members.get(day, {})
        if len(members) < MIN_UNIVERSE:
            raise ValueError(f"{day} 沪深估值成员不足，暂停长区间研究")
        covered = sum(valid_bar(panel.prices.get(key, {}).get(day), False) for key in members)
        if covered < MIN_PRICE_SHARE * len(members):
            raise ValueError(f"{day} 有效复权日线不足 90%，暂停长区间研究")
    return window["holdoutDays"]


def verify_program(window, program):
    if str(program.start) != window["start"] or program.holdoutDays != window["holdoutDays"]:
        raise ValueError("策略程序与冻结的日频研究区间不一致")
