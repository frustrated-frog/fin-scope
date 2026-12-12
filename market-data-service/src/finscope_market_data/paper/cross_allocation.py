"""Optional ranked daily targets, using only the closing book and that date's quotes."""
from datetime import date
from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..forecast.trading_calendar import consecutive_observed_sessions
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE, minimum_hold_ready, one_lot_cost, trading_lot
from .portfolio_math import aligned_covariance, optimized_weights


class RankedTargets(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    ranked: list[str] = Field(max_length=6000)
    slots: int = Field(ge=1, le=100)
    exposure: float = Field(ge=0., le=1.)
    maxWeight: float = Field(default=1., gt=0., le=1.)
    rankBuffer: int = Field(default=0, ge=0, le=6000)
    minimumHold: int = Field(default=0, ge=0, le=60)
    rebalanceBand: float = Field(default=0., ge=0., le=1.)
    # Supplying same-horizon forecasts opts into comparing the cost of a replacement.
    expectedReturns: dict[str, float] | None = None
    allocation: Literal["EQUAL", "MIN_VARIANCE", "RISK_PARITY"] = "EQUAL"
    horizon: int = Field(default=1, ge=1, le=10)

    @model_validator(mode="after")
    def check_ranking(self):
        if len(self.ranked) != len(set(self.ranked)):
            raise ValueError("候选排名不能重复")
        if self.expectedReturns is not None and set(self.ranked) != self.expectedReturns.keys():
            raise ValueError("换仓比较需要为每只候选提供同期限预期收益")
        return self


def risk_sample(panel, day, codes, horizon):
    """Trailing, non-overlapping holding periods. Never bridge a missing session."""
    window = min(20, 60 // horizon)
    count = window * horizon + 1
    days = sorted(d for d in panel.index if d <= day)[-count:]
    if len(days) < count or days[-1] != day:
        return None, []
    dates = list(map(date.fromisoformat, days))
    if not all(consecutive_observed_sessions(a, b) for a, b in zip(dates, dates[1:])):
        return None, []
    histories = {}
    for code in codes:
        closes = [panel.close(d, code) for d in days]
        if not all(p and isfinite(p) and p > 0 for p in closes):
            return None, []
        bars = [dict(at=days[i], close=closes[i]) for i in range(0, count, horizon)]
        histories[code] = [dict(dailyWindow=bars)]
    return aligned_covariance(codes, histories, window)


def switch_cost(value):
    return 2 * max(MIN_COMMISSION, value * COMMISSION_RATE) + value * (SELL_TAX + 2 * SLIPPAGE)


def select(plan, book, prices, day):
    equity = book["equity"]
    budget = equity * plan.exposure
    held = book["positions"]
    eligible = []
    for code in plan.ranked:
        price = prices.get(code)
        if not price or not isfinite(price) or price <= 0:
            continue
        unit = price * trading_lot(code)
        if unit <= equity * plan.maxWeight and unit <= budget:
            eligible.append(code)
    # Only retain names explicitly eligible under today's strategy. Exclusions always take precedence.
    locked, preferred = [], []
    for rank, code in enumerate(eligible):
        if code not in held:
            continue
        if plan.minimumHold and not minimum_hold_ready(held[code], day, plan.minimumHold):
            locked.append(code)
        elif rank < plan.slots + plan.rankBuffer:
            preferred.append(code)
    chosen = []
    cash_limit = equity - book.get("dividendReceivable", 0.)
    for code in dict.fromkeys(locked + preferred + eligible):
        unit = prices[code] * trading_lot(code) if code in held else one_lot_cost(code, prices[code])
        gross = prices[code] * trading_lot(code)
        if gross <= budget and unit <= cash_limit:
            chosen.append(code)
            budget -= gross
            cash_limit -= unit
        if len(chosen) == plan.slots:
            break
    forecasts = plan.expectedReturns
    if forecasts and chosen:
        value = equity * min(plan.maxWeight, plan.exposure / len(chosen))
        retained = [c for c in eligible if c in held and c not in chosen]
        retained.sort(key=forecasts.get, reverse=True)
        for new in sorted((c for c in chosen if c not in held), key=forecasts.get):
            available = min(budget + trading_lot(new) * prices[new], cash_limit + one_lot_cost(new, prices[new]))
            old = next((c for c in retained if trading_lot(c) * prices[c] <= available), None)
            if old and (forecasts[new] - forecasts[old]) * value <= switch_cost(value):
                retained.remove(old)
                chosen[chosen.index(new)] = old
                budget += trading_lot(new) * prices[new] - trading_lot(old) * prices[old]
                cash_limit += one_lot_cost(new, prices[new]) - trading_lot(old) * prices[old]
    return chosen


def targets(plan, book, prices, panel, day):
    if not plan.ranked or not plan.exposure:
        return {}, {}
    if not any(prices.get(c) for c in plan.ranked):
        return None, {"reason": "缺少候选未复权收盘，保留原计划"}
    codes = select(plan, book, prices, date.fromisoformat(day))
    if not codes:
        return {}, {"reason": "可用仓位不足一手"}
    total = min(plan.exposure, plan.maxWeight * len(codes))
    weights = [total / len(codes)] * len(codes)
    summary = dict(method="EQUAL", horizon=plan.horizon, maxWeight=plan.maxWeight)
    if len(codes) > 1 and plan.allocation != "EQUAL":
        cov, dates = risk_sample(panel, day, codes, plan.horizon)
        if cov is not None:
            weights = optimized_weights(cov, plan.allocation, total, plan.maxWeight)
            summary.update(method=plan.allocation, intervals=len(dates), through=dates[-1][1])
        else:
            summary.update(reason="连续共同样本不足或波动为零，按等权配置")
    result = {code: weight for code, weight in zip(codes, weights) if weight > 1e-10}
    if plan.rebalanceBand:
        fixed = {}
        for code in result.keys() & book["positions"].keys():
            pos = book["positions"][code]
            current = pos["price"] * sum(q for _, q in pos["lots"]) / book["equity"]
            if current <= plan.maxWeight and abs(result[code] - current) <= plan.rebalanceBand:
                fixed[code] = current
        if sum(fixed.values()) <= total:
            adjustable = sum(w for c, w in result.items() if c not in fixed)
            factor = min(1., (total - sum(fixed.values())) / adjustable) if adjustable else 1.
            result = {c: fixed.get(c, w * factor) for c, w in result.items() if fixed.get(c, w * factor) > 0}
    return result, summary
