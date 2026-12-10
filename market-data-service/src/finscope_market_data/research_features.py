"""One dated feature frame for factor research, financial snapshots and pricing models."""
from datetime import date

import numpy as np
import pandas as pd

from .discovery.daily_matrix import FEATURES
from .forecast.trading_calendar import consecutive_observed_sessions
from .research_statements import StatementHistory
from .research_fundamentals import FUNDAMENTALS, daily_facts

TECHNICAL = (*FEATURES, ("avg_amount_20", "20 日均成交额", "元"))
FIELDS = (*TECHNICAL, *FUNDAMENTALS)


class HistoricalFeatures:
    def __init__(self, keys, dates, prices, history, *, price_basis="QFQ"):
        self.history = history
        self.dates = {day: i for i, day in enumerate(dates)}
        self.keys = pd.Index(sorted(keys))
        self.statements = (StatementHistory(history.root, [k[3:] for k in self.keys], history.end + "T23:59:59.999999")
                           if history is not None else None)
        self.close = np.full((len(dates), len(keys)), np.nan)
        self.amount = np.full_like(self.close, np.nan)
        self.streak = np.zeros_like(self.close, dtype=np.int16)
        previous = None
        for i, day in enumerate(dates):
            for j, key in enumerate(self.keys):
                bar = prices.get(key, {}).get(day)
                if bar and bar[2] == price_basis and bar[1] and bar[1] > 0 and np.isfinite(bar[1]) and bar[3] and bar[3] > 0:
                    self.close[i, j] = bar[1]
                    if len(bar) > 4 and bar[4] and np.isfinite(bar[4]) and bar[4] > 0:
                        self.amount[i, j] = bar[4]
            current = date.fromisoformat(day)
            contiguous = previous is not None and consecutive_observed_sessions(previous, current)
            self.streak[i] = np.where(np.isfinite(self.close[i]), self.streak[i-1]+1 if contiguous else 1, 0)
            previous = current

    def technical(self, day, members):
        index = pd.Index(members)
        frame = pd.DataFrame(np.nan, index=index, columns=[key for key, _, _ in TECHNICAL])
        i = self.dates.get(day)
        if i is None or not len(index) or self.keys.empty:
            return frame
        j = self.keys.get_indexer(index)
        # Each frame uses a fresh cut of the market data, including for fixed membership.
        first = max(0, i-60)
        c = self.close[first:i+1, j]
        streak = self.streak[i, j]
        for n, key in ((1, "return_1"), (5, "momentum_5"), (20, "relative_momentum_20"), (60, "momentum_60")):
            if len(c) > n:
                frame[key] = np.where(streak > n, c[-1] / c[-n-1] - 1., np.nan)
        if len(c) >= 20:
            amount = self.amount[i-19:i+1, j]
            frame["avg_amount_20"] = np.where(streak >= 20, amount.mean(axis=0), np.nan)
        if len(c) > 20:
            r = c[-20:] / c[-21:-1] - 1.
            frame["volatility_20"] = np.where(streak > 20, np.sqrt((r*r).mean(axis=0)), np.nan)
            base = self.amount[i-20:i, j].mean(axis=0)
            frame["amount_ratio_20"] = np.where(streak > 20, self.amount[i, j] / base, np.nan)
        if len(c) >= 60:
            recent = c[-60:]
            drawdowns = recent / np.maximum.accumulate(recent, axis=0) - 1.
            frame["drawdown_60"] = np.where(streak >= 60, drawdowns.min(axis=0), np.nan)
        # A caller can request a security outside this panel's price universe.
        frame.loc[j < 0, :] = np.nan
        return frame

    def frame(self, members, day, cutoff):
        frame = self.technical(day, list(members))
        records = list(daily_facts(self.history, members, day, cutoff))
        facts = pd.DataFrame([{**values, **self.statements.quality(key[3:], cutoff, industry)}
                              for key, industry, values, _ in records], index=frame.index,
                             columns=[k for k, _, _ in FUNDAMENTALS], dtype=float)
        frame = frame.join(facts)
        frame["industry"] = [r[1] for r in records]
        return frame, [r[3] for r in records]
