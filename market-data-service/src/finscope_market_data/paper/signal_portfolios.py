"""Continuous paper books driven by a shared, decision-time cross-sectional ranking."""
from collections import Counter, defaultdict, deque
from datetime import datetime, time
from math import isfinite
from statistics import fmean, pstdev
from typing import Literal

import numpy as np

from pydantic import BaseModel, Field, model_validator

from ..forecast.trading_calendar import next_session
from ..overnight.engine import expected_times
from ..portfolio_allocation import AllocationUnavailable, risk_allocation
from ..portfolio_covariance import estimate_matrix
from . import classic_components
from .actions import apply_entitlements
from .cross_targets import allocations, lot
from .engine import INTERVAL, SHANGHAI, execute, money, new_book

Allocation = Literal["EQUAL", "SCORE", "INVERSE_VOL", "RISK_BUDGET", "MIN_VARIANCE"]


class PortfolioStudy(BaseModel):
    factor: str = Field(min_length=1, max_length=120)
    signal_clock: str = "14:45"
    capitals: list[float] = Field(default_factory=lambda: [10000, 100000], min_length=1, max_length=4)
    counts: list[int] = Field(default_factory=lambda: [1, 3], min_length=1, max_length=4)
    hold_days: list[int] = Field(default_factory=lambda: [1, 3], min_length=1, max_length=4)
    exit_clock: str = "09:35"  # bar END; orders fill at its open
    methods: list[Allocation] = Field(default_factory=lambda: ["EQUAL", "SCORE", "INVERSE_VOL", "RISK_BUDGET", "MIN_VARIANCE"], min_length=1, max_length=5)
    exposure: float = Field(default=.96, gt=0, le=1, allow_inf_nan=False)

    @property
    def entry_clock(self):
        return (datetime.strptime(self.signal_clock, "%H:%M") + 2 * INTERVAL).strftime("%H:%M")

    @model_validator(mode="after")
    def check(self):
        clocks = expected_times("15:00")
        if self.signal_clock not in clocks or self.entry_clock not in clocks or self.exit_clock not in clocks:
            raise ValueError("请选择有效的五分钟信号、入场和退出窗口")
        if len(set(self.methods)) != len(self.methods):
            raise ValueError("配置方法不能重复")
        for items, lower, upper in ((self.capitals, 1, 1e10), (self.counts, 1, 48), (self.hold_days, 1, 20)):
            if len(set(items)) != len(items) or any(not lower <= x <= upper for x in items):
                raise ValueError("本金、每日入选数及持有期限须在范围内且不重复")
        return self

    def evaluate(self, panel, observations):
        candidates = {at.date(): factors[self.factor] for at, factors in observations
                      if at.strftime("%H:%M") == self.signal_clock and factors.get(self.factor)}
        return compare(panel, candidates, self)


def market_frames(panel, candidates, config):
    """Index a common tape once, including empty trading windows and dated entitlements."""
    if not candidates:
        return []
    first = min(candidates)
    quotes = defaultdict(dict)
    risks = defaultdict(dict)
    slots = {clock: i for i, clock in enumerate(expected_times("15:00"))}
    times = {config.signal_clock, config.entry_clock, config.exit_clock, "15:00"}
    last = None
    for code, rows in panel.items():
        history = deque(maxlen=12)
        previous = None
        for bar in rows:
            at = bar.observed_at
            clock = at.strftime("%H:%M")
            if clock not in slots:
                continue
            valid = getattr(bar, "actionsVerified", False)
            if not valid or getattr(bar, "actions", ()):
                history.clear()
            elif previous and previous.observed_at.date() == at.date():
                if slots[clock] == slots[previous.observed_at.strftime("%H:%M")] + 1:
                    history.append((at, bar.close / previous.close - 1))
                else:
                    history.clear()
            elif previous and (next_session(previous.observed_at.date()) != at.date()
                               or previous.observed_at.strftime("%H:%M") != "15:00" or clock != "09:35"):
                history.clear()
            previous = bar if valid else None
            if at.date() < first:
                continue
            if clock == "15:00":
                last = max(last, at) if last else at
            if clock in times or getattr(bar, "actions", ()):
                quotes[at][code] = bar
            if clock == config.signal_clock and valid and len(history) == history.maxlen:
                risks[at.date()][code] = dict(history)
    if last is None:
        return []
    day = first
    while day is not None and day <= last.date():
        for clock in times:
            at = datetime.combine(day, time.fromisoformat(clock), SHANGHAI)
            if at <= last:
                quotes.setdefault(at, {})
        day = next_session(day)
    return [(at, quotes[at], risks.get(at.date(), {})) for at in sorted(quotes) if at <= last]


def value(book, marks):
    held = sum(marks[c] * sum(q for _, q in pos["lots"]) for c, pos in book["positions"].items())
    return money(book["cash"] + book.get("dividendReceivable", 0.) + held), held


def funding_weights(ranked, histories, method):
    """Freeze method-specific targets once per signal, independently of capital and lot rounding."""
    if not ranked:
        return {}, {}
    if method in ("EQUAL", "SCORE"):
        weights = classic_components.portfolio(ranked, {}, ranked, dict(allocation=method, maxWeight=1., exposure=1.))
        # Score percentiles are computed in ascending order; every book executes in the original ranking.
        return {code: weights[code] for code in ranked}, {}
    vols = {c: pstdev(histories[c].values()) for c in ranked if c in histories}
    picked = [c for c in ranked if vols.get(c, 0.) > 1e-12]
    skipped = {"决策前波动样本不足或为零": len(ranked) - len(picked)}
    if not picked:
        return {}, skipped
    total = len(picked)/len(ranked)
    if method == "INVERSE_VOL" or len(picked) == 1:
        data = {c: {"volatility": vols[c]} for c in picked}
        weights = classic_components.portfolio(picked, data, ranked, dict(allocation="INVERSE_VOL", maxWeight=1., exposure=total))
    else:
        dates = sorted(set.intersection(*(set(histories[c]) for c in picked)))
        if len(dates) < 12:
            return {}, {**skipped, "缺少同步风险样本": len(picked)}
        returns = np.array([[histories[c][t] for c in picked] for t in dates])
        covariance, _ = estimate_matrix(returns, "LEDOIT_WOLF")
        try:
            solved = risk_allocation(covariance, method, total)
        except AllocationUnavailable:
            return {}, {**skipped, "组合风险优化未收敛": len(picked)}
        weights = {c: w for c, w in zip(picked, solved) if w > 1e-8}
    return weights, skipped


def entry_plan(book, weights, quotes, config, capital_days, pooled, marks, blocked):
    if not weights:
        return {}
    # Each day's new cohort gets at most its share of equity. Prior cohorts keep their lots.
    equity, _ = value(book, marks)
    budget = min(book["cash"], equity * config.exposure / capital_days)
    prices = {c: quotes[c].close for c in weights}
    if pooled:
        _, shares = allocations(new_book(budget), weights, prices)
    else:
        shares = {c: int(budget*w / prices[c]) // lot(c) * lot(c) for c, w in weights.items()}
    blocked["可分配预算不足一手"] += sum(q == 0 for q in shares.values())
    return {c: shares[c] for c in weights if shares[c]}


def match(book, orders, side, quotes, at, blocked, consumed, *, events=None, plan_at=None, available=None):
    gross = 0.
    for code, qty in orders.items():
        bar = quotes.get(code)
        opened = (at - INTERVAL).isoformat()
        order = dict(side=side, code=code, maxShares=qty, planAt=plan_at or opened, available=available or opened)
        if available and datetime.fromisoformat(available) > at - INTERVAL:
            event = dict(order, action="未成交", reason="决定完成时已过预定开盘")
        elif bar is None or not getattr(bar, "actionsVerified", False) or getattr(bar, "estimated_volume", False):
            event = dict(order, action="未成交", reason="缺少可核验的五分钟行情")
        else:
            event = execute(book, order, bar, at, liquidity_left=max(0, int(.05 * bar.volume) - consumed[code]))
        if events is not None:
            events.append(event)
        filled = event.get("quantity", 0)
        consumed[code] += filled
        if filled:
            gross += filled * event["price"]
        if filled < qty:
            blocked[event.get("reason", "部分成交，余量未成交")] += 1
    return gross


def replay(frames, plans, config, capital, count, holding, method, pooled):
    book = new_book(capital)
    marks, pending = {}, {}
    curve = []
    blocked = Counter()
    flows = Counter()
    gross = drawdown = 0.
    peak = capital
    # FIFO lots are sold at the first scheduled exit window on/after maturity; retry unsold lots daily.
    due = {}
    for at, quotes, _ in frames:
        day = at.date()
        clock = at.strftime("%H:%M")
        consumed = Counter()
        events = []
        for code, bar in quotes.items():
            previous = book.get("dividendReceivable", 0.)
            apply_entitlements(book, code, getattr(bar, "actions", ()))
            flows[code] += book.get("dividendReceivable", 0.) - previous
            book["anchors"].setdefault(code, bar.open)
        if clock == config.exit_clock:
            sells = {code: sum(q for bought, q in pos["lots"] if bought in due and due[bought] <= day)
                     for code, pos in book["positions"].items()}
            gross += match(book, {c: q for c, q in sells.items() if q}, "SELL", quotes, at, blocked, consumed, events=events)
        if clock == config.entry_clock:
            gross += match(book, pending, "BUY", quotes, at, blocked, consumed, events=events)
            pending = {}
        for event in events:
            if event["action"] == "成交":
                direction = 1 if event["side"] == "SELL" else -1
                flows[event["code"]] += direction * money(event["quantity"] * event["price"])
        for c, bar in quotes.items():
            marks[c] = bar.close
        if clock == config.signal_clock:
            weights, skipped = plans.get((day, count, method), ({}, {}))
            blocked.update(skipped)
            pending = entry_plan(book, weights, quotes, config, holding, pooled, marks, blocked)
            maturity = day
            for _ in range(holding):
                maturity = next_session(maturity)
                if maturity is None:
                    break
            if maturity is not None:
                due[day.isoformat()] = maturity
        if clock == "15:00":
            nav, held = value(book, marks)
            peak = max(peak, nav)
            drawdown = max(drawdown, 1 - nav/peak)
            stale = sum(c not in quotes or not getattr(quotes[c], "actionsVerified", False) for c in book["positions"])
            curve.append(dict(day=day.isoformat(), equity=nav, cash=book["cash"], exposure=held/nav,
                              positions=len(book["positions"]), stale=stale))
    nav, held = value(book, marks)
    for code, position in book["positions"].items():
        flows[code] += sum(q for _, q in position["lots"]) * marks[code]
    return dict(grossPnlByCode={c: money(v) for c, v in flows.items() if v}, capital=capital, count=count, hold=holding, method=method, pooled=pooled, equity=nav,
                net=nav/capital-1, realized=book["realized"], unrealized=money(held-sum(p["cost"] for p in book["positions"].values())),
                receivable=book.get("dividendReceivable", 0.), cash=book["cash"], fees=book["fees"], fills=book["fills"],
                turnover=gross/capital, drawdown=drawdown, meanExposure=fmean(d["exposure"] for d in curve) if curve else None,
                blocked={k: v for k, v in blocked.items() if v}, positions=len(book["positions"]), curve=curve)


def allocation_pairs(arms):
    """Isolate weighting by matching every other portfolio setting."""
    groups = defaultdict(dict)
    for arm in arms:
        if arm["method"] in ("EQUAL", "SCORE"):
            groups[arm["capital"], arm["count"], arm["hold"], arm["pooled"]][arm["method"]] = arm
    pairs = []
    for (capital, count, hold, pooled), group in groups.items():
        if len(group) != 2:
            continue
        score, equal = group["SCORE"], group["EQUAL"]
        net = money(score["equity"] - equal["equity"])
        fee_saving = money(equal["fees"] - score["fees"])
        gross = money(net - fee_saving)
        a, b = score["grossPnlByCode"], equal["grossPnlByCode"]
        stocks = {code: money(a.get(code, 0) - b.get(code, 0)) for code in sorted(a.keys() | b.keys())}
        pairs.append(dict(capital=capital, count=count, hold=hold, pooled=pooled,
                          net=net / capital, netYuan=net, feeSaving=fee_saving, gross=gross,
                          stocks=sorted(((c, v) for c, v in stocks.items() if v), key=lambda x: -abs(x[1])),
                          rounding=money(gross - sum(stocks.values()))))
    return pairs


def compare(panel, candidates, config):
    frames = market_frames(panel, candidates, config)
    rankings, plans = {}, {}
    for at, quotes, risks in frames:
        if at.strftime("%H:%M") == config.signal_clock:
            scores = candidates.get(at.date(), {})
            ranked = [(c, s) for c, s in scores.items() if c in quotes and quotes[c].actionsVerified and isfinite(s)]
            if ranked:
                rankings[at.date()] = sorted(ranked, key=lambda pair: (-pair[1], pair[0]))
                for count in config.counts:
                    selected = dict(rankings[at.date()][:count])
                    for method in config.methods:
                        plans[at.date(), count, method] = funding_weights(selected, risks, method)
    arms = [replay(frames, plans, config, capital, count, holding, method, pooled)
            for capital in config.capitals for count in config.counts for holding in config.hold_days
            for method in config.methods for pooled in (False, True)] if rankings else []
    return dict(terms=config.model_dump(), rankings={d.isoformat(): rows[:max(config.counts)] for d, rows in rankings.items()},
                arms=arms, pairs=allocation_pairs(arms))
