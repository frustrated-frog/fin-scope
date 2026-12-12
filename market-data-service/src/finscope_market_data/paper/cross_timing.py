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


def environment(panel, day, rows):
    """Measure breadth before the strategy screen. Missing/partial markets are not weak markets."""
    returns = [r["relative_momentum_20"] for r in rows.values()
               if r.get("relative_momentum_20") is not None and isfinite(r["relative_momentum_20"])]
    size = len(panel.members.get(day, {}))
    count = len(returns)
    breadth = sum(v > 0 for v in returns) / count if count >= 100 and count * 2 >= size else None
    week, month = _index_move(panel, day, 5), _index_move(panel, day)
    if month is None or breadth is None:
        regime = Regime.UNKNOWN
    elif month < 0 and breadth < .5:
        regime = Regime.WEAK
    elif month > 0 and breadth > .5:
        regime = Regime.STRONG
    else:
        regime = Regime.MIXED
    return MarketClose(day, regime, week, month, breadth, count, size)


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


def sale_outcomes(days, signals, orders):
    """Show next-open outcomes without feeding them back into the signal."""
    sells = {(o["at"][:10], o["code"]): o for o in orders if o["side"] == "SELL"}
    upcoming = dict(zip(days, days[1:]))
    for day, events in signals.items():
        for event in events:
            if event["kind"] != "EXIT":
                continue
            next_day = upcoming.get(day)
            order = sells.get((next_day, event["code"]))
            if order:
                event.update(executionDay=next_day, shares=order.get("quantity", 0), outcome=order["fillStatus"])
            else:
                event["outcome"] = "NO_ORDER" if next_day else "SAMPLE_END"


def holding_momentum(panel, day, code, row):
    # A holding need not still pass today's screen.
    if row is None:
        key = stock_key(code)
        row = panel.features.technical(day, [key]).loc[key]
    value = row.get("momentum_5")
    return float(value) if value is not None and isfinite(value) else None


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

    def __init__(self, runtime, panel, market):
        self.runtime = runtime
        self.panel = panel
        self.market = market

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        holdings = {}
        for code, item in portfolio["positionDetails"].items():
            stale = item["stale"]
            holdings[code] = dict(
                drawdown=None if stale else lot_drawdown(self.panel, code, item["oldestLotDate"], day),
                momentum5=None if stale else holding_momentum(self.panel, day, code, rows.get(code)),
            )
        inputs = dict(portfolio, marketClose=asdict(self.market[day]), holdingTiming=holdings)
        return self.runtime.decide_cross_section(rows, day, capital=capital, control=control, portfolio=inputs)
