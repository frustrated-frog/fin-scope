"""Close-only experiments on persistent earnings, repeat entries and risk budgets."""
from datetime import date
from math import isfinite

from ..forecast.trading_calendar import consecutive_observed_sessions
from .cross_timing import Regime


def growth_history(statements, code, day):
    """Compare standalone quarters, using only statement versions disclosed by this close."""
    quarters = statements.quarters(code, day + "T15:00:00", count=7)
    if len(quarters) != 7:
        return None
    growth = []
    for recent, prior in zip(quarters[:3], quarters[4:]):
        profit, base = recent.get("netProfit"), prior.get("netProfit")
        if any(v is None or not isfinite(v) for v in (profit, base)):
            return None
        growth.append(profit > base > 0)
    streak = growth.index(False) if False in growth else len(growth)
    return dict(period=quarters[0]["period"], growing=sum(growth), streak=streak)


def persistence(panel, frames):
    return {day: {code: value for code in rows
                  if (value := growth_history(panel.features.statements, code, day))}
            for day, rows in frames.items()}


def prioritize(plan, held, history, *, valuation=False):
    # Freeze incumbents, unobserved names and the tail. Ties keep the parent order.
    head = [c for c in plan.ranked if c not in held][:2 * plan.slots]
    ranked = plan.ranked.copy()
    positions = {c: i for i, c in enumerate(ranked) if c in head and c in history}
    promoted = {}

    def score(code):
        item = history[code]
        return item["score"] if valuation else item["growing"] + item["streak"]

    ordered = sorted(positions, key=score, reverse=True)
    for i, code in zip(positions.values(), ordered):
        ranked[i] = code
        if positions[code] > i:
            promoted[code] = dict(kind="VALUE_PICK" if valuation else "DURABLE_PICK",
                                  code=code, before=positions[code] + 1, after=i + 1,
                                  **history[code])
    return plan.model_copy(update={"ranked": ranked}), promoted


class RepeatEntry:
    """A rejected sale or a partial reduction never starts the ten-session window."""

    def __init__(self):
        self.held = set()
        self.sold = {}

    def settle(self, day, positions, dates):
        self.sold = {c: start for c, start in self.sold.items()
                     if c not in positions and dates[day] - dates[start] < 10}
        for code in self.held - positions.keys():
            self.sold[code] = day
        self.held = set(positions)

    def path(self, panel, day, code):
        start = self.sold[code]
        days = sorted(d for d in panel.index if start <= d <= day)
        dates = list(map(date.fromisoformat, days))
        closes = [panel.close(d, code) for d in days]
        result = dict(soldAt=start, priorLow=None, today=None)
        if (len(closes) >= 2 and all(closes)
                and all(consecutive_observed_sessions(a, b) for a, b in zip(dates, dates[1:]))):
            result.update(priorLow=min(closes[:-1]) / closes[0] - 1, today=closes[-1] / closes[-2] - 1)
        return result

    def check(self, panel, day, code, row, market):
        path = self.path(panel, day, code)
        start = path["soldAt"]
        strength = row.get("relative_momentum_20")
        event = dict(kind="WAIT", code=code, soldAt=start, momentum=strength, index20=market.index20)
        if strength is None or market.index20 is None or (day != start and path["priorLow"] is None):
            return dict(event, reason="连续行情不足")
        if strength <= max(0., market.index20):
            return dict(event, reason="20 日涨幅未同时超过零和指数")
        if day == start or path["priorLow"] >= 0:
            return dict(event, reason="尚未出现离场后的回调")
        event.update(pullback=path["priorLow"], today=path["today"])
        if path["today"] <= 0:
            return dict(event, reason="回调后尚未收涨")
        return dict(event, kind="REENTER", reason="强势股回调后收涨")


class CycleProgram:
    """Optional Astra context. One instance per book, including in comparison replays."""

    def __init__(self, runtime, panel, mode, histories, *, prices=None):
        if (mode not in ("DURABLE", "REENTRY", "FAIR_GROWTH") or (mode != "REENTRY" and histories is None)
                or (mode == "FAIR_GROWTH" and prices is None)):
            raise ValueError("日频策略研究输入无效")
        self.runtime = runtime
        self.panel = panel
        self.histories = histories
        self.prices = prices if mode == "FAIR_GROWTH" else None
        self.repeat = RepeatEntry() if mode == "REENTRY" else None

    def settle(self, day, positions):
        if self.repeat:
            self.repeat.settle(day, positions, self.panel.features.dates)

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        if self.repeat:
            recent = {c: self.repeat.path(self.panel, day, c) for c in rows if c in self.repeat.sold}
            inputs = dict(portfolio, recentExits=recent)
        else:
            inputs = dict(portfolio, earningsHistory=self.histories[day])
            if self.prices is not None:
                inputs["peerValuation"] = self.prices[day]
        return self.runtime.decide_cross_section(rows, day, capital=capital, control=control, portfolio=inputs)


def scale_budget(weights, held, market, signals, *, new_only):
    scale = {Regime.STRONG: 1., Regime.UNKNOWN: 1., Regime.MIXED: .75,
             Regime.WEAK: .75 if market.rebound else .5}[market.regime]
    adjusted = {c: w if new_only and c in held else w * scale for c, w in weights.items()}
    signals.append(dict(kind="BUDGET", code="", regime=market.regime, rebound=market.rebound,
                        index20=market.index20, breadth=market.breadth, scale=scale, newOnly=new_only,
                        base=sum(weights.values()), target=sum(adjusted.values())))
    return adjusted


def record_exposure(book, signals, day):
    """Join the actual following close, including the effect of lot rounding and failed orders."""
    for event in signals:
        if event["kind"] == "BUDGET" and not book.get("stale") and book["equity"] > 0:
            value = book["equity"] - book["cash"] - book.get("dividendReceivable", 0.)
            event.update(nextDay=day, nextExposure=value / book["equity"])
