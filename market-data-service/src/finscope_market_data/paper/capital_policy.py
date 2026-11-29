"""Account exposure policies applied to an existing strategy's sleeve of stocks.

A market observation belongs to the previous completed exchange session. No
cross-sectional score, order or fill is used to set the market exposure signal.
"""

from collections import deque
from datetime import date, datetime, time
from math import prod, sqrt
from statistics import stdev
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from finscope_market_data.financial_statistics import BENCHMARK, daily_sample
from finscope_market_data.forecast.trading_calendar import previous_session
from .engine import SHANGHAI

Method = Literal["TREND", "VOLATILITY", "BREADTH"]
Leg = Literal["FIXED", "DYNAMIC", "MATCHED"]
POLICY_VERSION = 1


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    version: Literal[1] = POLICY_VERSION
    method: Method
    leg: Leg
    fixed: float = Field(ge=0, le=1)
    study: int = Field(gt=0)


def market_series(store, end, limit=1260):
    if not store:
        return {}
    bars = store.daily_history_as_of(BENCHMARK, str(end), limit + 21)
    if not bars:
        return {}
    start = date.fromisoformat(bars[0].trade_date)
    returns = daily_sample([b for b in bars if b.volume > 0], start, end, symbol=BENCHMARK)[0]
    breadth = {}
    for day, retrieved, ratio in store.observed_breadth(str(start), str(end)):
        if retrieved and ratio is not None and 0 <= ratio <= 1:
            observed = datetime.fromisoformat(retrieved)
            if observed.tzinfo is None:
                continue
            local = observed.astimezone(SHANGHAI)
            if str(local.date()) == day and local.time() >= time(15):
                breadth[day] = (local.isoformat(), ratio)
    recent = deque(maxlen=20)
    prior = None
    rows = {}
    for day, (before, change) in sorted(returns.items()):
        if before != prior:
            recent.clear()
        recent.append(change)
        prior = day
        if len(recent) < 20:
            continue
        momentum = prod(1 + value for value in recent) - 1
        state = "UP" if momentum > 0.02 else "DOWN" if momentum < -0.02 else "RANGE"
        observed, ratio = breadth.get(str(day), (None, None))
        rows[str(day)] = dict(
            day=str(day),
            trend=state,
            return20=momentum,
            vol20=stdev(recent) * sqrt(252),
            breadth=ratio,
            breadthAt=observed,
        )
    return dict(list(rows.items())[-limit:])


def as_of(series, at):
    day = previous_session(at.date())
    return series.get(str(day)) if day else None


def timing(method, market):
    if not market:
        return None
    if method == "TREND":
        return {"UP": 1.0, "RANGE": 0.65, "DOWN": 0.35}[market["trend"]]
    if method == "VOLATILITY":
        return min(1.0, 0.15 / market["vol20"]) if market["vol20"] > 0 else 1.0
    if method == "BREADTH":
        breadth = market["breadth"]
        if breadth is not None:
            return 1.0 if breadth >= 0.6 else 0.35 if breadth <= 0.4 else 0.65
    return None


def scale_selection(selection, method, leg, fixed, market):
    """Preserve relative weights and the base strategy's security and exposure limits."""
    if selection.get("skipped"):
        return selection
    base = selection["targets"]
    ceiling = sum(base.values())
    signal = timing(method, market)
    decision = dict(
        method=method,
        leg=leg,
        marketDay=market["day"] if market else None,
        ceiling=ceiling,
        signal=signal,
        target=None,
    )
    if signal is None and ceiling > 0:
        return {
            **selection,
            "targets": {},
            "skipped": "前一交易日的择时数据不足，保留持仓",
            "capital": decision,
        }
    budget = 1.0 if leg == "FIXED" else fixed if leg == "MATCHED" else signal or 0.0
    target = min(budget, ceiling)
    decision["target"] = target
    risk = dict(selection.get("risk") or {})
    if risk.get("annualVol") is not None and ceiling:
        risk["annualVol"] *= target / ceiling
    return {
        **selection,
        "capital": decision,
        "risk": risk,
        "targets": {code: target * weight / ceiling for code, weight in base.items()} if ceiling else {},
    }


class ManagedSelection:
    """Adapter shared by the historical paper matcher and the ongoing paper account."""

    def __init__(self, runtime, method, leg, fixed, series):
        self.runtime, self.method, self.leg = runtime, method, leg
        self.fixed, self.series = fixed, series

    def decide(self, histories, book, at, equity):
        _, scores = self.runtime.decide(histories, book, at, equity)
        state = book.get("strategyState", {})
        selection = state.get("selection", {})
        if selection.get("at") == at.isoformat():
            state["selection"] = scale_selection(
                selection, self.method, self.leg, self.fixed, as_of(self.series, at)
            )
        return {}, scores
