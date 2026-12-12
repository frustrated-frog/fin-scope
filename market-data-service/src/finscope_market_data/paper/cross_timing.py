"""Conditions available at the closing decision, before the next opening auction."""
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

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
