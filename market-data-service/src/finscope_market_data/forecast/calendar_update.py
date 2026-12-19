"""Extend a verified calendar at the year boundary without blocking market service startup."""

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..providers import exchange_calendar
from ..providers.base import ProviderError
from .trading_calendar import extend_verified_year, verified_through

log = logging.getLogger(__name__)
INVALID = (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError)


def archive_path(root, year):
    return root / "exchange-calendar" / f"sse-{year}.json"


def restore(root):
    while True:
        year = verified_through() + 1
        path = archive_path(root, year)
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_bytes())
            extend_verified_year(year, exchange_calendar.verify(year, data))
        except INVALID as exc:
            log.warning("交易日历档案未通过核验 year=%s reason=%s", year, type(exc).__name__)
            return


async def refresh(root, api, today):
    year = verified_through() + 1
    if year > today.year + int(today.month == 12):
        return
    async with asyncio.timeout(20):
        evidence = await exchange_calendar.fetch(year, api)
    if evidence is None:
        log.info("等待交易所年度休市安排 year=%s", year)
        return
    intervals = exchange_calendar.verify(year, evidence)
    path = archive_path(root, year)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as output:
        json.dump(evidence, output, ensure_ascii=False, allow_nan=False)
    try:
        Path(output.name).replace(path)
    finally:
        Path(output.name).unlink(missing_ok=True)
    extend_verified_year(year, intervals)
    log.info("交易日历已核验 year=%s sessions=%s", year, len(evidence["sessions"]))


async def maintain(root, api, stop):
    while not stop.is_set():
        try:
            await refresh(root, api, datetime.now(exchange_calendar.SHANGHAI).date())
        except (ProviderError, *INVALID) as exc:
            log.warning("交易日历未扩展 reason=%s", getattr(exc, "error_type", type(exc).__name__))
        try:
            await asyncio.wait_for(stop.wait(), timeout=6 * 3600)
        except TimeoutError:
            pass
