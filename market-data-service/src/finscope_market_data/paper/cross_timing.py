"""Conditions available at the closing decision, before the next opening auction."""
from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
from math import isfinite

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..research_panel import stock_key
from .cross_allocation import _index_move


class Regime(StrEnum):
    STRONG = "偏强"
    MIXED = "分化"
    WEAK = "偏弱"
    UNKNOWN = "样本不足"


@dataclass(frozen=True)
class MarketClose:
    day: str
    regime: Regime
    index5: float | None
    index20: float | None
    breadth: float | None
    covered: int
    universe: int
    index1: float | None
    breadth1: float | None
    rebound: bool


def breadth_of(rows, field, size):
    returns = [r[field] for r in rows.values() if r.get(field) is not None and isfinite(r[field])]
    count = len(returns)
    if count < 100 or count * 2 < size:
        return None, count
    return sum(v > 0 for v in returns) / count, count


def environment(panel, day, rows):
    """Measure breadth before the strategy screen. Missing/partial markets are not weak markets."""
    size = len(panel.members.get(day, {}))
    breadth, count = breadth_of(rows, "relative_momentum_20", size)
    daily, _ = breadth_of(rows, "return_1", size)
    today = _index_move(panel, day, 1)
    week, month = _index_move(panel, day, 5), _index_move(panel, day)
    if month is None or breadth is None:
        regime = Regime.UNKNOWN
    elif month < 0 and breadth < .5:
        regime = Regime.WEAK
    elif month > 0 and breadth > .5:
        regime = Regime.STRONG
    else:
        regime = Regime.MIXED
    rebound = regime == Regime.WEAK and today is not None and today > 0 and daily is not None and daily > .5
    return MarketClose(day, regime, week, month, breadth, count, size, today, daily, rebound)


class ReentryDelay:
    """Start counting only once a trailing exit has actually removed the holding."""
    def __init__(self):
        self.pending = set()
        self.resume = {}

    def settle(self, held, session):
        for code in self.pending - held.keys():
            self.resume[code] = session + 5
        self.pending.clear()
        self.resume = {c: end for c, end in self.resume.items() if end > session and c not in held}


def execution_outcomes(days, signals, orders):
    """Join next-open fills to both legs only after the entire sample has been replayed."""
    executions = {(o["at"][:10], o["side"], o["code"]): o for o in orders}
    upcoming = dict(zip(days, days[1:]))

    def result(next_day, side, code):
        order = executions.get((next_day, side, code))
        if order:
            return dict(executionDay=next_day, shares=order.get("quantity", 0), outcome=order["fillStatus"])
        return dict(outcome="NO_ORDER" if next_day else "SAMPLE_END")

    for day, events in signals.items():
        next_day = upcoming.get(day)
        for event in events:
            kind = event["kind"]
            if kind in ("EXIT", "ROTATE", "TRIM", "SHORTEN"):
                event.update(result(next_day, "SELL", event["code"]))
            if kind == "ROTATE":
                event["purchase"] = result(next_day, "BUY", event["candidate"])
            elif kind in ("RELEASE", "SIZE", "PICK", "REENTER", "DURABLE_PICK", "VALUE_PICK", "WINNER"):
                event.update(result(next_day, "BUY", event["code"]))


def holding_indicators(panel, day, code, row):
    # A holding need not still pass today's screen.
    if row is None:
        key = stock_key(code)
        row = panel.features.technical(day, [key]).loc[key]
    return tuple(float(v) if v is not None and isfinite(v) else None
                 for v in (row.get("momentum_5"), row.get("volatility_20")))


def lot_drawdown(panel, code, first, day):
    """Signed drawdown over the surviving lots, requiring an unbroken adjusted price history."""
    if not first:
        return None
    days = [d for d in panel.days if first <= d <= day]
    if not days or days[0] != first or days[-1] != day:
        return None
    dates = list(map(date.fromisoformat, days))
    if not all(consecutive_observed_sessions(x, y) for x, y in zip(dates, dates[1:])):
        return None
    closes = [panel.close(d, code) for d in days]
    if any(value is None for value in closes):
        return None
    return round(closes[-1] / max(closes) - 1, 12)


class TimingProgram:
    """Supply only the current day's context to an opted-in research script, never the frozen parent."""

    def __init__(self, runtime, panel, market, *, quality=None):
        self.runtime = runtime
        self.panel = panel
        self.market = market
        self.quality = quality

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        holdings = {}
        for code, item in portfolio["positionDetails"].items():
            stale = item["stale"]
            week, volatility = (None, None) if stale else holding_indicators(self.panel, day, code, rows.get(code))
            holdings[code] = dict(
                drawdown=None if stale else lot_drawdown(self.panel, code, item["oldestLotDate"], day),
                momentum5=week, volatility20=volatility,
            )
        inputs = dict(portfolio, marketClose=asdict(self.market[day]), holdingTiming=holdings)
        if self.quality is not None:
            inputs["entryQuality"] = self.quality[day]
        return self.runtime.decide_cross_section(rows, day, capital=capital, control=control, portfolio=inputs)
