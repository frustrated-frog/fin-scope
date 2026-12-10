"""Build daily observations from dated, published membership and completed local prices."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .discovery import daily_matrix
from .research_fundamentals import FinancialHistory
from .research_features import HistoricalFeatures
from .forecast.trading_calendar import consecutive_observed_sessions, previous_session


class PanelQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: date
    end: date
    universe: Literal["DISCOVERY", "VALUATION"] = "DISCOVERY"
    preprocess: Literal["RAW", "STANDARD", "NEUTRAL"] = "RAW"
    ranking: Literal["POOL", "INDUSTRY"] = "POOL"
    horizon: Literal[1, 5, 20] = 1
    earnings: Literal["ALL", "GROWTH", "DECLINE"] = "ALL"
    snapshotDay: date | None = None
    poolDay: date | None = None  # Omit for historical, changing membership.
    market: Literal["ALL", "SH", "SZ"] = "ALL"
    benchmark: Literal["SH:000300", "SH:000001", "SZ:399006"] = "SH:000300"
    feature: Literal["return_1", "momentum_5", "relative_momentum_20", "momentum_60",
                     "volatility_20", "drawdown_60", "amount_ratio_20", "avg_amount_20", "cap", "pe", "pb", "roe", "revenue",
                     "cash_conversion_ttm", "accruals_to_assets", "asset_growth_yoy", "cash_roa_ttm", "profitable_quarters"] = "relative_momentum_20"
    window: Literal[5, 10, 20] = 10
    event: Literal["LIMIT_UP", "BROKEN_LIMIT", "EARNINGS"] = "LIMIT_UP"
    radius: Literal[1, 3, 5] = 3

    @model_validator(mode="after")
    def valid_period(self):
        if self.end < self.start or (self.end - self.start).days > 366 or (self.poolDay and self.poolDay > self.end):
            raise ValueError("请选择一年以内的日期区间，固定股票池日期不能晚于截止日")
        if self.snapshotDay and not self.start <= self.snapshotDay <= self.end:
            raise ValueError("截面日必须位于研究区间内")
        return self


def stock_key(code):
    if len(code) == 6 and code.isdigit():
        if code.startswith("6"):
            return "SH:" + code
        if code.startswith(("0", "3")):
            return "SZ:" + code
    return None


def valid_bar(bar, index):
    return (bar is not None and bar[2] in (("QFQ", "NONE") if index else ("QFQ",))
            and all(type(x) in (int, float) and isfinite(x) and x > 0 for x in (bar[0], bar[1], bar[3])))


@dataclass
class ResearchPanel:
    dates: list
    memberships: dict
    slices: list
    returns: dict
    intraday: dict
    aligned: dict
    benchmark: str
    cutoff: datetime
    fundamentals: FinancialHistory
    features: HistoricalFeatures
    eventPrices: dict | None = None


@lru_cache(maxsize=1)
def _prices(store, keys, first, last, revision):
    # Changes to any daily-bar snapshot increment the store revision.
    return store.research_prices(keys, first, last)


def build_panel(root, store, request, now):
    now = daily_matrix.local(now)
    if request.end > now.date():
        raise ValueError("研究截止日不能晚于今天")
    cutoff = min(now, datetime.combine(request.end, time.max, daily_matrix.ZONE))
    start, end = request.start.isoformat(), request.end.isoformat()
    fixed = request.poolDay.isoformat() if request.poolDay else None
    history = FinancialHistory(root, min(fixed or start, start), end)
    if request.universe == "VALUATION":
        archives = list(history.market_slices(request))
    else:
        archives = []
        for sample in daily_matrix.slices(root / "discovery-research", fixed or "", fixed or end, cutoff):
            rows = {}
            for row in sample["rows"]:
                key = stock_key(row["code"])
                if key and (request.market == "ALL" or key.startswith(request.market + ":")):
                    rows[key] = row
            archives.append((datetime.fromisoformat(sample["availableAt"]), sample["day"], rows))
    # Backfilled older archives must never displace a newer known trade-date slice.
    usable = []
    for item in sorted(archives, key=lambda entry: (entry[0], entry[1])):
        if not usable or item[1] > usable[-1][1]:
            usable.append(item)
    open_start = datetime.combine(request.start, time(9, 30), daily_matrix.ZONE)
    index = bisect_right([item[0] for item in usable], open_start)
    usable = usable[max(0, index - 1):]
    published = [item[0] for item in usable]
    keys = {key for _, _, rows in usable for key in rows}
    if store is None:
        raise ValueError("本地日线行情库未连接")
    prices = _prices(store, frozenset(keys | {request.benchmark}), (request.start - timedelta(days=120)).isoformat(),
                     end, store.daily_bar_revision())
    index_bars = prices.get(request.benchmark, {})
    sessions = sorted(day for day, bar in index_bars.items() if valid_bar(bar, True)
                      and datetime.combine(date.fromisoformat(day), time(15), daily_matrix.ZONE) <= cutoff)
    dates = [day for day in sessions if day >= start]
    aligned = {}
    returns, intraday = {}, {}
    for prior, day in zip(sessions, sessions[1:]):
        if day < start or not consecutive_observed_sessions(date.fromisoformat(prior), date.fromisoformat(day)):
            continue
        aligned[day] = prior
    for key, bars in prices.items():
        daily, oc = {}, {}
        for day in dates:
            bar = bars.get(day)
            if valid_bar(bar, key == request.benchmark):
                oc[day] = bar[1] / bar[0] - 1
                prior = bars.get(aligned.get(day))
                if valid_bar(prior, key == request.benchmark) and prior[2] == bar[2]:
                    daily[day] = bar[1] / prior[1] - 1
        returns[key], intraday[key] = daily, oc
    memberships = {}
    for day in dates:
        opening = datetime.combine(date.fromisoformat(day), time(9, 30), daily_matrix.ZONE)
        pos = bisect_right(published, opening) - 1
        if pos >= 0:
            candidate = usable[pos]
            if request.universe == "VALUATION" and not fixed and candidate[1] != str(previous_session(date.fromisoformat(day))):
                continue
            memberships[day] = candidate
    return ResearchPanel(dates, memberships, usable, returns, intraday, aligned, request.benchmark, cutoff, history,
                         HistoricalFeatures(keys, sessions, prices, history), prices)
