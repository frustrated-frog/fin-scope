"""Delayed-close historical signal screen with fractional weights and explicit cost sensitivity."""
from datetime import date
from dataclasses import dataclass, field
from statistics import stdev

from ..forecast.trading_calendar import consecutive_observed_sessions
from .cross_panel import period
from .engine import COMMISSION_RATE, SELL_TAX, SLIPPAGE


@dataclass
class Screen:
    cash: float = 1.
    legs: dict = field(default_factory=dict)
    pending: dict | None = None
    carried: int = 0
    turnover: float = 0.
    rebalances: int = 0
    fees: float = 0.
    nav: float = 1.

    def mark(self, close, day, *, count_missing=True):
        if count_missing:
            self.carried += sum(close(day, c) is None for c in self.legs)
        self.legs = {c: (q, close(day, c) or mark) for c, (q, mark) in self.legs.items()}
        values = {c: q * mark for c, (q, mark) in self.legs.items()}
        equity = self.cash + sum(values.values())
        desired = self.pending
        if desired is not None and values.keys() | desired.keys():
            for c in sorted(values.keys() | desired.keys()):
                price = close(day, c)
                if price is None:
                    continue
                before = values.get(c, 0.)
                target = equity * desired.get(c, 0.)
                delta = target - before
                if delta < 0:
                    self.trade(c, price, target, delta, COMMISSION_RATE + SELL_TAX + SLIPPAGE)
            for c, weight in desired.items():
                price = close(day, c)
                if price is None:
                    continue
                before = values.get(c, 0.)
                rate = COMMISSION_RATE + SLIPPAGE
                delta = min(max(0., equity * weight - before), self.cash / (1 + rate))
                if delta > 0:
                    self.trade(c, price, before + delta, delta, rate)
            self.rebalances += 1
        self.nav = self.cash + sum(q * mark for q, mark in self.legs.values())
        self.pending = None
        return self.nav

    def trade(self, code, price, target, delta, rate):
        self.cash -= delta + abs(delta) * rate
        self.fees += abs(delta) * rate
        self.turnover += abs(delta)
        if target > 0:
            self.legs[code] = (target / price, price)
        else:
            self.legs.pop(code, None)


def evaluate(panel, program, runtime, capital=None, *, aligned=False, selection=None):
    days = [d for d in panel.days if d >= str(program.start)]
    if len(days) < program.holdoutDays + 12:
        raise ValueError("档案日频样本无法覆盖所选开发段与留出段")
    split = len(days) - program.holdoutDays
    return [sample(panel, part, program, runtime, capital, aligned=aligned, selection=selection) for part in (days[:split], days[split:])]


def sample(panel, days, program, runtime, capital=None, *, aligned=False, selection=None, frozen=None):
    arms = Screen(), Screen()
    prior = None
    curve, sizes = [], []
    distinct = 0
    sessions_with_targets = 0
    decisions = {}
    for day in days:
        if aligned:
            curve.append(open_close(panel, arms, day, curve[-1][0] if curve else None))
        else:
            curve.append([day, *(arm.mark(panel.close, day) for arm in arms)])
        if frozen is not None:
            if day not in frozen:
                continue
            sizes.append(len(selection.sessions[day]["ready"]))
            for arm, weights in zip(arms, frozen[day]):
                arm.pending = weights
        else:
            key = period(day, program.cadence)
            if key == prior and selection is None:
                continue
            rows = panel.rows(day)
            if not rows:
                continue
            if selection is not None:
                rows = selection.apply(rows, day)
                if key == prior:
                    continue
                if not rows and selection.sessions[day]["candidates"]:
                    # No confirmable minute observations. Keep the last portfolio target.
                    continue
            prior = key
            sizes.append(len(rows))
            for control, arm in enumerate(arms):
                arm.pending = {} if not rows else runtime.decide_cross_section(rows, day, control=bool(control),
                                                           **({"capital": capital} if capital is not None else {}))
        if capital is not None:
            decisions[day] = [arm.pending for arm in arms]
        if day != days[-1]:
            distinct += arms[0].pending != arms[1].pending
            sessions_with_targets += bool(arms[0].pending)
    main, control = arms
    index = panel.index[days[-1]] / panel.index[days[0]] - 1
    highest, drawdown = 1., 0.
    for _, value, _ in curve:
        highest = max(highest, value)
        drawdown = max(drawdown, 1 - value / highest)
    return dict(start=days[0], end=days[-1], days=len(days), net=main.nav-1, baseline=control.nav-1, benchmark=index,
                maximumDrawdown=drawdown, carriedMarks=main.carried, turnover=main.turnover, estimatedCosts=main.fees,
                evaluatedSlices=len(sizes), maxStocks=max(sizes, default=0), distinctDecisions=distinct,
                sessionsWithTargets=sessions_with_targets, curve=curve, decisions=decisions, **volatility(curve))


def open_close(panel, arms, day, previous):
    consecutive = previous and consecutive_observed_sessions(date.fromisoformat(previous), date.fromisoformat(day))
    for arm in arms:
        if arm.pending is not None and consecutive:
            arm.mark(panel.opening, day, count_missing=False)
        arm.pending = None
    return [day, *(arm.mark(panel.close, day) for arm in arms)]


def align_frozen(panel, sample):
    """Evaluate the same saved signals, with next-open exposure and unchanged daily marks."""
    arms = Screen(), Screen()
    curve = []
    for day, *_ in sample["curve"]:
        curve.append(open_close(panel, arms, day, curve[-1][0] if curve else None))
        for arm, weights in zip(arms, sample["decisions"].get(day, ())):
            arm.pending = weights
    return dict(start=curve[0][0], end=curve[-1][0], days=len(curve), net=arms[0].nav-1,
                baseline=arms[1].nav-1, benchmark=sample["benchmark"], curve=curve, **volatility(curve))


def volatility(curve):
    def observed(column):
        moves = [current[column] / prior[column] - 1 for prior, current in zip(curve, curve[1:]) if prior[column] > 0]
        return stdev(moves) if len(moves) >= 2 else None

    return dict(dailyVolatility=observed(1), baselineDailyVolatility=observed(2))
