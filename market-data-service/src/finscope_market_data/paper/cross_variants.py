"""Timing and single-rule comparisons on a frozen, daily, portfolio-aware Astra ranking."""
from collections import defaultdict
from enum import StrEnum
from math import isfinite
from statistics import median

import pandas as pd

from ..research_panel import stock_key, valid_bar
from .cross_allocation import RankedTargets, _index_move
from .cross_timing import ReentryDelay, Regime


class Rule(StrEnum):
    ORIGINAL = "原策略"
    CHASE = "追涨"
    PULLBACK = "趋势回调"
    STABLE = "回调企稳"
    TRAIL = "移动止盈"
    FADE = "趋势衰减"
    LOSS = "亏损退出"
    QUALITY = "综合选股"
    MARKET = "弱市等企稳"
    CONFIRM = "相对强度止盈"
    DELAY = "止盈后缓买"
    ADAPTIVE = "择时与止盈"


ENTRY = (Rule.CHASE, Rule.PULLBACK, Rule.STABLE)
EXIT = (Rule.TRAIL, Rule.FADE, Rule.LOSS)
TRAILING = (Rule.TRAIL, Rule.CONFIRM, Rule.DELAY, Rule.ADAPTIVE)
MARKET_FILTER = (Rule.MARKET, Rule.ADAPTIVE)
CONFIRMATION = (Rule.CONFIRM, Rule.ADAPTIVE)
DESCRIPTION = {
    Rule.MARKET: "沪深 300 二十日下跌且同期上涨股票不足一半时，新仓须此前四日累计下跌、当日收平或上涨。未买入的预算留作现金。",
    Rule.CONFIRM: "浮盈达到 6% 后，收盘自峰值回落 3% 且近五日不强于沪深 300 时退出。回落达 6% 或缺相对强度时，沿用移动止盈。",
    Rule.DELAY: "沿用 6% 启动、回落 3% 的移动止盈。实际卖清后，接下来五个交易日不开回同一只股票，预算留作现金。",
    Rule.ADAPTIVE: "弱市只开企稳新仓，盈利持仓同时用相对强度确认止盈。保留原策略的卖出条件，不延迟买回。",
    Rule.ORIGINAL: "独立运行冻结的原主策略，所有版本沿用相同候选、仓位约束与撮合规则。",
    Rule.CHASE: "仅当日和近五日收益都为正时允许新开仓。",
    Rule.PULLBACK: "近二十日上涨、近五日回调时允许新开仓。",
    Rule.STABLE: "此前四日累计下跌、当日收平或上涨时允许新开仓。",
    Rule.TRAIL: "持仓收盘浮盈达到 6% 后，从持有期收盘峰值回落 3% 时退出。",
    Rule.FADE: "持仓近五日收益和二十日收益同时转为非正时退出。",
    Rule.LOSS: "按实际含费成本计算，收盘浮亏达到 6% 时退出。",
    Rule.QUALITY: "新仓原排名占一半。余下按行业二十日涨幅中位数（至少 8 只）、前日主力净流入占成交额、经营现金流 / 平均资产分配 40%、30%、30%。沪深 300 近二十日下跌时改为 20%、20%、60%。",
}


def admits(rule, row):
    today = row.get("return_1")
    week = row.get("momentum_5")
    month = row.get("relative_momentum_20")
    if week is None:
        return False
    if rule == Rule.CHASE:
        return today is not None and today > 0 and week > 0
    if rule == Rule.PULLBACK:
        return month is not None and month > 0 and week < 0
    # (1 + week) / (1 + today) < 1, without a division at the boundary.
    return today is not None and today >= 0 and week < today


def industry_strength(rows):
    groups = defaultdict(list)
    for row in rows.values():
        sector = row.get("industry")
        value = row.get("relative_momentum_20")
        if sector and sector not in ("未分类", "未知") and value is not None:
            groups[sector].append(value)
    return {sector: median(values) for sector, values in groups.items() if len(values) >= 8}


def quality_scores(panel, day, rows, strength, flows):
    market = _index_move(panel, day)
    values = {}
    for code, row in rows.items():
        sector = strength.get(row.get("industry"))
        profit = row.get("cash_roa_ttm")
        previous, flow = flows.get((day, code), (None, None))
        if sector is None or profit is None or market is None or flow is None or previous >= day:
            continue
        bar = panel.prices.get(stock_key(code), {}).get(previous)
        if valid_bar(bar, False) and len(bar) > 4 and bar[4] and isfinite(bar[4]) and bar[4] > 0:
            values[code] = (sector, flow / bar[4], profit)
    if not values:
        return {}
    ranks = pd.DataFrame.from_dict(values, orient="index").rank(pct=True)
    weights = [.2, .2, .6] if market < 0 else [.4, .3, .3]
    return ranks.dot(weights).to_dict()


def rerank(ranked, held, scores):
    # Preserve occupied slots in the parent ranking, including names lacking a full observation.
    places = [i for i, code in enumerate(ranked) if code not in held and code in scores]
    order = sorted(places, key=lambda i: (i / len(ranked) - scores[ranked[i]], i))
    updated = ranked.copy()
    for target, source in zip(places, order):
        updated[target] = ranked[source]
    return updated


class Variant:
    """One independent book per rule and sample. Only completed closes can update the peak."""

    def __init__(self, parent, rule, panel, scores, market=None):
        self.parent = parent
        self.rule = rule
        self.panel = panel
        self.scores = scores
        self.peaks = {}
        self.market = market or {}
        self.signals = defaultdict(list)
        self.delay = ReentryDelay()

    def allow_targets(self, day, weights, held, rows):
        # Apply after allocation. Never redistribute skipped budgets to the remaining positions.
        if not weights or self.rule not in (*MARKET_FILTER, Rule.DELAY):
            return weights
        if self.rule in MARKET_FILTER:
            state = self.market.get(day)
            if not state or state.regime != Regime.WEAK:
                return weights
            skipped = {c for c in weights.keys() - held.keys() if not admits(Rule.STABLE, rows.get(c, {}))}
            kind = "SKIP"
        else:
            skipped = weights.keys() & self.delay.resume.keys()
            kind = "DELAY"
        for code in sorted(skipped):
            self.signals[day].append(dict(kind=kind, code=code, weight=weights[code]))
        return {c: w for c, w in weights.items() if c not in skipped}

    def trailing_exit(self, day, code, price, cost, row):
        bar = self.panel.prices.get(stock_key(code), {}).get(day)
        if not valid_bar(bar, False):
            return False
        # Adjusted closes give a comparable high across an ex-date, not a trade price.
        high, armed = self.peaks.get(code, (bar[1], False))
        high = max(high, bar[1])
        armed = armed or round(price / cost - 1, 12) >= .06
        self.peaks[code] = high, armed
        retreat = round(1 - bar[1] / high, 12)
        if not armed or retreat < .03:
            return False
        state = self.market.get(day)
        if row is None and state and state.index5 is not None:
            key = stock_key(code)
            row = self.panel.features.technical(day, [key]).loc[key]
        week = row.get("momentum_5") if row is not None else None
        if week is not None and not isfinite(week):
            week = None
        stronger = state and state.index5 is not None and week is not None and week > state.index5
        defer = self.rule in CONFIRMATION and stronger and retreat < .06
        self.signals[day].append(dict(kind="DEFER" if defer else "EXIT", code=code,
                                      retreat=retreat, stock5=week))
        return not defer

    def exits(self, day, held, rows):
        self.peaks = {c: v for c, v in self.peaks.items() if c in held}
        remove = set()
        for code, position in held.items():
            if position["stale"] or not position["averageCost"]:
                continue
            price, cost = position["price"], position["averageCost"]
            if self.rule == Rule.LOSS and price <= cost * .94:
                remove.add(code)
            elif self.rule == Rule.FADE:
                row = rows.get(code)
                if row is None:
                    key = stock_key(code)
                    row = self.panel.features.technical(day, [key]).loc[key]
                if all(row.get(k) is not None and row[k] <= 0 for k in ("momentum_5", "relative_momentum_20")):
                    remove.add(code)
            elif self.rule in TRAILING and self.trailing_exit(day, code, price, cost, rows.get(code)):
                remove.add(code)
        return remove

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        plan = self.parent.decide_cross_section(rows, day, capital=capital, control=False, portfolio=portfolio)
        if self.rule == Rule.ORIGINAL:
            return plan
        held = portfolio["positionDetails"]
        if self.rule == Rule.DELAY:
            self.delay.settle(held, self.panel.features.dates[day])
        remove = self.exits(day, held, rows) if self.rule in EXIT or self.rule in TRAILING else set()
        if self.rule in TRAILING:
            # If the parent already called for an exit, do not attribute it to the new rule.
            if isinstance(plan, RankedTargets):
                eligible = set(plan.ranked)
            else:
                eligible = set(held if plan is None else plan)
            remove.intersection_update(eligible)
            if day in self.signals:
                self.signals[day] = [s for s in self.signals[day] if s["code"] in eligible]
            if self.rule == Rule.DELAY:
                self.delay.pending.update(remove)
        if plan is None:
            if not remove:
                return None
            return {c: p["weight"] for c, p in held.items() if c not in remove and p["weight"] > 0}
        if not isinstance(plan, RankedTargets):
            if plan:
                raise ValueError("单项研究只适用于返回 ranked 的持仓策略")
            return plan
        if self.rule in ENTRY:
            ranked = [c for c in plan.ranked if c in held or admits(self.rule, rows.get(c, {}))]
        elif self.rule == Rule.QUALITY:
            ranked = rerank(plan.ranked, held, self.scores[day])
        else:
            ranked = [c for c in plan.ranked if c not in remove]
        if ranked == plan.ranked:
            return plan
        forecasts = {c: plan.expectedReturns[c] for c in ranked} if plan.expectedReturns is not None else None
        return plan.model_copy(update={"ranked": ranked, "expectedReturns": forecasts})
