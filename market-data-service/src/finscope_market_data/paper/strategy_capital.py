"""Scheduled allocation across funded strategy sleeves using flow-adjusted closing NAVs."""
from datetime import date
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..portfolio_allocation import AllocationPolicy, AllocationUnavailable, allocate
from ..portfolio_statistics import PortfolioMoments
from ..forecast.trading_calendar import next_session
from . import strategy_ledger as ledger
from . import portfolio_evaluation as ev


class CapitalMandate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    method: Literal["FIXED", "EQUAL", "MIN_VARIANCE", "RISK_PARITY", "UTILITY", "DYNAMIC_BUDGET", "CAPACITY"] = "FIXED"
    cycle: Literal["WEEKLY", "MONTHLY", "QUARTERLY"] = "MONTHLY"
    window: int = Field(default=20, ge=5, le=120)
    cap: float = Field(default=1, gt=0, le=1)
    reserve: float = Field(default=0, ge=0, lt=1)
    capacities: dict[str, float] = Field(default_factory=dict, max_length=16)
    members: dict[str, float] = Field(default_factory=dict, max_length=16)
    riskBudgets: dict[str, float] = Field(default_factory=dict, max_length=16)
    aversion: float = Field(default=3, gt=0, le=50)
    costs: float = Field(default=10, ge=0, le=500)

    @model_validator(mode="after")
    def valid(self):
        if self.members and (min(self.members.values()) <= 0 or abs(sum(self.members.values())-1) > 1e-8):
            raise ValueError("策略初始预算之和须等于 100%")
        if any(not k.isdigit() or int(k) < 1 for k in self.members.keys() | self.capacities.keys() | self.riskBudgets.keys()):
            raise ValueError("无效的策略编号")
        if any(v <= 0 for v in [*self.capacities.values(), *self.riskBudgets.values()]):
            raise ValueError("容量和风险预算必须为正数")
        return self


def due(day, cycle):
    current = date.fromisoformat(day)
    following = next_session(current)
    if following is None:
        return False
    if cycle == "WEEKLY":
        return current.isocalendar()[:2] != following.isocalendar()[:2]
    if cycle == "QUARTERLY":
        return (current.year, (current.month-1)//3) != (following.year, (following.month-1)//3)
    return current.month != following.month


def history(state, keys, day, window):
    nav = {k: ledger.valuation(state, k)["nav"] for k in keys}
    rows = state.setdefault("capitalHistory", [])
    if not rows or rows[-1]["day"] != day:
        rows.append(dict(day=day, nav=nav))
        del rows[:-(window+1)]
    returns = []
    for a, b in zip(rows, rows[1:]):
        if not ev.adjacent(a["day"], b["day"]) or min(a["nav"].values()) <= 0:
            returns.clear()
        else:
            returns.append([b["nav"][k]/a["nav"][k]-1 for k in keys])
    return np.asarray(returns)


def risk_report(weights, cov):
    if cov is None:
        return None, None
    marginal = cov @ weights
    variance = float(weights @ marginal)
    if variance <= 1e-16:
        return 0., None
    return float(np.sqrt(252*variance)), (weights*marginal/variance).tolist()


def close_allocation(state, spec, at, volumes):
    policy, day = spec.capitalPolicy, at[:10]
    keys = list(spec.budgets())
    capital = {k: ledger.valuation(state, k)["equity"] for k in state["sleeves"]}
    equity = sum(capital.values())
    reference = np.array([capital[k]/equity for k in keys])
    matrix = history(state, keys, day, policy.window)
    cov = PortfolioMoments(matrix).covariance if len(matrix) >= policy.window else None
    vol, risk = risk_report(reference, cov)
    corr = None
    if cov is not None:
        moments = PortfolioMoments(matrix)
        corr = [[moments.correlation(i,j) for j in range(len(keys))] for i in range(len(keys))]
    limits = {}
    for k in keys:
        bound = min(equity * policy.cap, policy.capacities.get(k, equity))
        if policy.method == "CAPACITY":
            for c, w in state["signals"].get(k, {}).items():
                if w > 0:
                    daily = ev.liquidity(volumes, c, day) or 0
                    bound = min(bound, daily*state["marks"].get(c, 0)*spec.policy.participation/w)
        limits[k] = bound
    event = dict(method=policy.method, cycle=policy.cycle, samples=len(matrix), correlation=corr, keys=keys,
                 capacities=limits, vol=vol, risk=risk, updated=False, reason="沿用上一期资本预算")
    event["targetRiskBudget"] = state.get("targetRiskBudget")
    state["capitalDecision"] = event
    if state.get("capitalAt") and not due(day, policy.cycle):
        return
    if state.get("capitalAt") == day:
        return
    method = policy.method
    desired = np.array(list(spec.budgets().values())) if method == "FIXED" else np.full(len(keys), 1/len(keys))
    risk_budget = np.array([policy.riskBudgets.get(k, 1.) for k in keys])
    if method in ("MIN_VARIANCE", "RISK_PARITY", "UTILITY", "DYNAMIC_BUDGET"):
        if cov is None or min(cov.diagonal()) < 1e-15:
            event["reason"] = "策略净值窗口不足，沿用预算并执行容量上限"
            existing = state["capitalWeights"]
            weights = {k: min(existing[k], limits[k]/equity) for k in keys}
            weights["reserve"] = max(0., 1-sum(weights.values()))
            if any(abs(existing[k]-w) > 1e-8 for k,w in weights.items()):
                state["capitalWeights"] = weights
                ledger.settle_budgets(state, at)
            return
        if method == "DYNAMIC_BUDGET":
            recent = np.std(matrix[-max(3, len(matrix)//3):], axis=0, ddof=1)
            risk_budget *= np.clip(np.sqrt(cov.diagonal())/np.maximum(recent, 1e-8), .25, 2)
        from ..expected_returns import ForecastPolicy
        objective = {"MIN_VARIANCE":"MIN_VARIANCE", "UTILITY":"MAX_UTILITY"}.get(method, "RISK_BUDGET")
        period = {"WEEKLY":5, "MONTHLY":21, "QUARTERLY":63}[policy.cycle]
        try:
            result = allocate(matrix, reference, risk_budget, [None]*len(keys),
                AllocationPolicy(method=objective, cash=policy.reserve, costBps=policy.costs),
                forecast=ForecastPolicy(aversion=policy.aversion, horizon=period), with_frontier=False)
        except AllocationUnavailable as exc:
            event["reason"] = str(exc)
            return
        desired = np.array(result["target"]["weights"])
    else:
        desired *= 1-policy.reserve
    weights = {k: float(min(max(0., w), limits[k]/equity)) for k,w in zip(keys, desired)}
    weights["reserve"] = max(0., 1-sum(weights.values()))
    state["capitalWeights"] = weights
    state["capitalAt"] = day
    state["targetRiskBudget"] = (risk_budget/risk_budget.sum()).tolist() if method in ("DYNAMIC_BUDGET", "RISK_PARITY") else None
    event.update(updated=True, reason="按资本政策重算，超出容量的资金预留现金",
                 targetRiskBudget=state["targetRiskBudget"])
    ledger.settle_budgets(state, at)


def look_through(state, covariance, equity):
    if not state.get("capitalDecision"):
        return
    event = state["capitalDecision"]
    codes = sorted(c for c, groups in state["owners"].items() if sum(groups.values()) > 0)
    if not codes:
        event.update(stockRisk=None, stockVol=0.)
        return
    if any(c not in covariance or any(k not in covariance[c] for k in codes) for c in codes):
        event.update(stockRisk=None, stockVol=None)
        return
    exposures = np.array([[state["owners"][c].get(k, 0)*state["marks"][c]/equity for c in codes] for k in event["keys"]])
    cov = np.array([[covariance[c][k] for k in codes] for c in codes])
    total = exposures.sum(axis=0)
    var = total @ cov @ total
    event.update(stockRisk=(exposures @ cov @ total/var).tolist() if var > 1e-16 else None,
                 stockVol=float(np.sqrt(252*max(0., var))))
