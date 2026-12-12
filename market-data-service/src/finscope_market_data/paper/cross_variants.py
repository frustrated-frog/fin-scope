"""Single-rule comparisons on a frozen, daily, portfolio-aware Astra ranking."""
from collections import defaultdict
from enum import StrEnum
from math import isfinite
from statistics import median

import pandas as pd

from ..research_panel import stock_key, valid_bar
from .cross_allocation import RankedTargets, _index_move


class Rule(StrEnum):
    ORIGINAL = "原策略"
    CHASE = "追涨"
    PULLBACK = "趋势回调"
    STABLE = "回调企稳"
    TRAIL = "移动止盈"
    FADE = "趋势衰减"
    LOSS = "亏损退出"
    QUALITY = "综合选股"


ENTRY = (Rule.CHASE, Rule.PULLBACK, Rule.STABLE)
EXIT = (Rule.TRAIL, Rule.FADE, Rule.LOSS)
DESCRIPTION = {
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

    def __init__(self, parent, rule, panel, scores):
        self.parent = parent
        self.rule = rule
        self.panel = panel
        self.scores = scores
        self.peaks = {}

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
            elif self.rule == Rule.TRAIL:
                bar = self.panel.prices.get(stock_key(code), {}).get(day)
                if not valid_bar(bar, False):
                    continue
                # Adjusted closes give a comparable high across an ex-date, not a trade price.
                high, armed = self.peaks.get(code, (bar[1], False))
                high = max(high, bar[1])
                armed = armed or price >= cost * 1.06
                self.peaks[code] = high, armed
                if armed and bar[1] <= high * .97:
                    remove.add(code)
        return remove

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        plan = self.parent.decide_cross_section(rows, day, capital=capital, control=False, portfolio=portfolio)
        if self.rule == Rule.ORIGINAL:
            return plan
        held = portfolio["positionDetails"]
        remove = self.exits(day, held, rows) if self.rule in EXIT else set()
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
