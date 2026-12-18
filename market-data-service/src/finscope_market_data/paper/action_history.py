"""Share a fresh full event list, never a negative inference from a failed date query."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..models import CorporateActionsData, DataCapability, StockSymbol
from ..providers.base import ProviderError
from ..providers.fuyao import FuyaoMarketDataProvider
from .engine import SHANGHAI
from .research_rights import valid_terms

log = logging.getLogger(__name__)
SOURCE = FuyaoMarketDataProvider.provider_code


@dataclass(frozen=True)
class ActionHistory:
    symbol: StockSymbol
    received: datetime
    events: dict

    def select(self, start, end):
        if start > end or end > str(self.received.date()):
            return None
        return [dict(event) for day, event in self.events.items() if start <= day <= end]

    def evidence(self, start, end):
        events = self.select(start, end)
        if events is None or (end == str(self.received.date()) and self.received.hour < 15):
            return None
        return {
            "instrumentCode": f"{self.symbol.code}.{self.symbol.market.value}",
            "source": SOURCE,
            "fromDate": start,
            "throughDate": end,
            "exDates": sorted(event["ex_date"] for event in events),
            "historyCount": len(self.events),
            "retrievedAt": self.received.isoformat(),
        }


def verified_history(envelope, symbol):
    if (
        envelope.quality_status not in ("FRESH_PRIMARY", "FRESH_FALLBACK")
        or envelope.source_code != SOURCE
        or envelope.symbol != symbol
        or envelope.retrieved_at.tzinfo is None
        or envelope.data is None
    ):
        return None
    result = CorporateActionsData.model_validate(envelope.data)
    if result.symbol != symbol or not result.items:
        return None
    events = {}
    for action in result.items:
        event = action.model_dump(mode="json")
        day = event["ex_date"]
        if date.fromisoformat(day).isoformat() != day or day in events and events[day] != event:
            return None
        # An ex-date with incomplete terms must still block an "empty" confirmation.
        if not valid_terms(event) or event["allotment_ratio"]:
            event["termsKnown"] = False
        events[day] = event
    return ActionHistory(symbol, envelope.retrieved_at.astimezone(SHANGHAI), events)


class ActionHistoryCache:
    """One lookup per security across daily and minute books; retry misses after a short cooldown."""

    def __init__(self):
        self.entries = {}
        self.locks = {}

    async def get(self, router, limit, code):
        if router is None:
            return None
        async with self.locks.setdefault(code, asyncio.Lock()):
            now = datetime.now(SHANGHAI)
            saved = self.entries.get(code)
            if saved:
                at, history = saved
                ttl = timedelta(minutes=15) if history else timedelta(seconds=45)
                if (
                    now.date() == at.date()
                    and (now.hour >= 15) == (at.hour >= 15)
                    and timedelta(0) <= now - at < ttl
                ):
                    return history
            symbol = StockSymbol(market="SH" if code.startswith("6") else "SZ", code=code)
            history = None
            try:
                async with limit:
                    envelope = await router.fetch(DataCapability.CORPORATE_ACTIONS, symbol)
                history = verified_history(envelope, symbol)
            except (ProviderError, ValueError, OSError, TimeoutError) as error:
                log.info(
                    "权益历史暂不可用 code=%s reason=%s",
                    code,
                    getattr(error, "error_type", type(error).__name__),
                )
            self.entries[code] = (now, history)
            return history
