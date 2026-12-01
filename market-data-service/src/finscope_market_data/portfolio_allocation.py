"""Long-only allocation against a single aligned sample. All weights refer to total equity."""
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy.optimize import LinearConstraint, linprog, minimize

from .portfolio_statistics import PortfolioMoments, TRADING_YEAR


class AllocationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    method: Literal["MIN_VARIANCE", "TARGET_RETURN", "MAX_SHARPE", "RISK_BUDGET", "MAX_UTILITY", "ROBUST_UTILITY"] = "MIN_VARIANCE"
    cash: float = Field(default=0, ge=0, le=1)
    cap: float = Field(default=1, gt=0, le=1)
    sectorCap: float | None = Field(default=None, gt=0, le=1)
    maxTurnover: float = Field(default=1, ge=0, le=1)
    costBps: float = Field(default=0, ge=0, le=1000)
    targetReturn: float = Field(default=0, ge=-5, le=10)
    riskFree: float = Field(default=0, ge=0, le=0.25)


class AllocationUnavailable(ValueError):
    """The requested objective or constraints do not yield a usable allocation."""


class FeasiblePortfolio:
    """Variables are risky weights and their absolute changes from the reference weights."""

    def __init__(self, current, policy, sectors, *, flexible_cash=False, industry_caps=None):
        self.n = n = len(current)
        self.exposure = 1 - policy.cash
        self.current = current
        self.bounds = [(0, policy.cap)] * n + [(0, 1)] * n
        self.total = np.r_[np.ones(n), np.zeros(n)]
        eye = np.eye(n)
        a = [*np.column_stack((eye, -eye)), *np.column_stack((-eye, -eye))]
        b = [*current, *(-current)]
        self.flexible_cash = flexible_cash
        if not flexible_cash and self.exposure > n * policy.cap + 1e-10:
            raise AllocationUnavailable("单项上限合计不足以达到目标总仓位。可提高上限或增加预留现金。")
        if policy.sectorCap is not None:
            if any(not group for group in sectors):
                raise AllocationUnavailable("所选标的缺少截止日可核验的行业归属。可调整标的或取消行业上限。")
            for sector in sorted(set(sectors)):
                a.append(np.r_[[float(s == sector) for s in sectors], np.zeros(n)])
                b.append(min(policy.sectorCap, (industry_caps or {}).get(sector, policy.sectorCap)))
        if flexible_cash:
            a.append(self.total)
            b.append(self.exposure)
        trades = np.r_[np.zeros(n), np.ones(n)]
        if flexible_cash:
            # Turnover includes the change in cash as well as absolute security trades.
            a.extend([trades + self.total, trades - self.total])
            b.extend([2 * policy.maxTurnover + current.sum(), 2 * policy.maxTurnover - current.sum()])
        self.a, self.b = np.array(a), np.array(b)
        closest = self.linear(trades)
        if not closest.success:
            raise AllocationUnavailable("行业与单项上限合计无法覆盖目标仓位。可放宽上限或增加预留现金。")
        self.initial = closest.x
        if flexible_cash:
            return
        cash_change = abs(self.exposure - sum(current))
        minimum = (closest.fun + cash_change) / 2
        if minimum > policy.maxTurnover + 1e-8:
            raise AllocationUnavailable(f"达到仓位和集中度要求至少需要单边换手 {minimum:.2%}，超过当前换手上限。")
        self.a = np.vstack((self.a, trades))
        self.b = np.r_[self.b, max(0., 2 * policy.maxTurnover - cash_change)]

    def linear(self, objective, *, fixed_loadings=(), values=()):
        rows, equality = list(fixed_loadings), list(values)
        if not self.flexible_cash:
            rows.insert(0, self.total)
            equality.insert(0, self.exposure)
        return linprog(objective, A_ub=self.a, b_ub=self.b, A_eq=rows or None,
                       b_eq=equality or None, bounds=self.bounds, method="highs")

    def minimize(self, objective, start, extra=(), *, trade_penalty=0.):
        constraints = [LinearConstraint(self.a, -np.inf, self.b), *extra]
        if not self.flexible_cash:
            constraints.append(LinearConstraint(self.total, self.exposure, self.exposure))
        def evaluate(x):
            value, gradient = objective(x[:self.n])
            return value + trade_penalty * x[self.n:].sum(), np.r_[gradient, np.full(self.n, trade_penalty)]
        result = minimize(evaluate, start, method="SLSQP", jac=True, bounds=self.bounds,
                          constraints=constraints, options={"ftol": 1e-12, "maxiter": 350})
        if not result.success or not np.isfinite(result.x).all():
            raise AllocationUnavailable("求解器未收敛。请检查样本波动与配置约束。")
        for constraint in constraints:
            value = constraint.A @ result.x
            if np.any(value > constraint.ub + 1e-7) or np.any(value < constraint.lb - 1e-7):
                raise AllocationUnavailable("求解结果未通过约束复核。")
        return result.x


def variance_at(covariance, weights):
    marginal = covariance @ weights
    return weights @ marginal, 2 * marginal


def minimum_variance(feasible, covariance, start):
    return feasible.minimize(lambda w: variance_at(covariance, w), start)


def risk_budget(feasible, cov, budgets):
    n = feasible.n
    def budget_loss(w):
        marginal = cov @ w
        v = float(w @ marginal)
        if v <= 1e-16:
            return 10., np.zeros(n)
        shares = w * marginal / v
        gap = shares - budgets
        derivative = (np.diag(marginal) + w[:, None] * cov - 2 * np.outer(shares, marginal)) / v
        return gap @ gap, 2 * gap @ derivative
    # A corner can be stationary for uncorrelated assets. Start inside the feasible set.
    eye = np.eye(n)
    corners = [feasible.linear(np.r_[-axis, np.zeros(n)]).x for axis in eye]
    interior = np.mean(corners, axis=0)
    return feasible.minimize(budget_loss, interior)


def risk_allocation(covariance, method, total):
    """Construct the chosen risky sleeve using the same objectives as the efficient frontier."""
    cov = np.array(covariance, dtype=float)
    cov /= max(1e-16, cov.diagonal().max())
    n = len(cov)
    feasible = FeasiblePortfolio(np.zeros(n), AllocationPolicy(cash=max(0., 1-total)), [None]*n)
    if method == "MIN_VARIANCE":
        selected = minimum_variance(feasible, cov, feasible.initial)
    else:
        selected = risk_budget(feasible, cov, np.full(n, 1/n))
    return selected[:n].tolist()


def allocate(matrix, current, budgets, sectors, policy, *, annual_mean=None, forecast=None, with_frontier=True):
    moments = PortfolioMoments(matrix)
    current, budgets = np.asarray(current, dtype=float), np.asarray(budgets, dtype=float)
    n = len(moments.mean)
    if current.shape != (n,) or not np.isfinite(current).all() or np.min(current) < 0 or sum(current) > 1 + 1e-9:
        raise ValueError("参考权重须与标的一一对应，非负且总和不超过 100%")
    if budgets.shape != (n,) or not np.isfinite(budgets).all() or np.min(budgets) <= 0 or len(sectors) != n:
        raise ValueError("风险预算须为正数，且预算与行业须对应每个标的")
    budgets = budgets / budgets.sum()
    feasible = FeasiblePortfolio(current, policy, sectors)
    mu = TRADING_YEAR * moments.mean if annual_mean is None else np.asarray(annual_mean)
    if mu.shape != (n,) or not np.isfinite(mu).all():
        raise AllocationUnavailable("预期收益与配置对象不匹配。")
    if policy.method in ("MAX_UTILITY", "ROBUST_UTILITY") and forecast is None:
        raise AllocationUnavailable("效用配置需要指定投资期限与风险厌恶系数。")
    cov = moments.covariance / max(1e-16, moments.covariance.diagonal().max())
    start = feasible.initial
    minimum = minimum_variance(feasible, cov, start)
    maximize_mean = np.r_[-mu, np.zeros(n)]
    maximum = feasible.linear(maximize_mean)
    if not maximum.success:
        raise AllocationUnavailable("在给定约束下无法确定收益上界。")
    high_return = float(-maximum.fun)
    # Two minimum-variance solutions may differ along the covariance null space.
    # Only the one with the highest mean belongs to the efficient frontier.
    eigenvalues, axes = np.linalg.eigh(cov)
    positive = eigenvalues > max(1., eigenvalues[-1]) * n * np.finfo(float).eps
    if not all(positive):
        loadings = np.pad(axes[:, positive].T, ((0, 0), (0, n)))
        tied = feasible.linear(maximize_mean, fixed_loadings=loadings, values=loadings @ minimum)
        if tied.success:
            minimum = tied.x
    low_return = float(minimum[:n] @ mu)

    def for_return(target, seed):
        if target <= low_return + 1e-10:
            return minimum
        if target > high_return + 1e-8:
            raise AllocationUnavailable(f"目标年化收益超过该样本和约束允许的上限 {high_return:.2%}。")
        return feasible.minimize(lambda w: variance_at(cov, w), seed, [LinearConstraint(np.r_[mu, np.zeros(n)], target, np.inf)])

    selected = minimum
    if policy.method == "TARGET_RETURN":
        selected = for_return(policy.targetReturn, maximum.x)
    elif policy.method == "MAX_SHARPE":
        if high_return <= policy.riskFree + 1e-10:
            raise AllocationUnavailable("可行组合均无正的样本超额收益，无法比较正夏普配置。")
        if low_return > policy.riskFree and moments.weighted_risk(minimum[:n])[0] < 1e-8:
            raise AllocationUnavailable("样本存在近零波动的正超额收益组合，夏普比率无法可靠估计。")
        def negative_sharpe(w):
            risk_sq, grad = variance_at(cov, w)
            risk = np.sqrt(max(risk_sq, 1e-18))
            premium = w @ mu - policy.riskFree
            return -premium / risk, -mu / risk + premium * grad / (2 * risk**3)
        selected = feasible.minimize(negative_sharpe, maximum.x)
        if moments.weighted_risk(selected[:n])[0] < 1e-8:
            raise AllocationUnavailable("样本存在近零波动的正超额收益组合，夏普比率无法可靠估计。")
    elif policy.method in ("MAX_UTILITY", "ROBUST_UTILITY"):
        annual_cov = moments.covariance * TRADING_YEAR
        # Standard error for annualized arithmetic means assuming independent daily innovations.
        radius = forecast.uncertainty * np.sqrt(TRADING_YEAR / len(matrix)) if policy.method == "ROBUST_UTILITY" else 0.
        def loss(w):
            var, grad = variance_at(annual_cov, w)
            vol = np.sqrt(max(0., var))
            value = -w @ mu + forecast.aversion * var / 2 + radius * vol
            gradient = -mu + forecast.aversion * grad / 2
            if vol > 1e-12:
                gradient += radius * grad / (2 * vol)
            return value, gradient
        # Charge one rebalance over the investment horizon; turnover includes buys and sells.
        annual_cost = policy.costBps / 10000 * TRADING_YEAR / forecast.horizon
        selected = feasible.minimize(loss, minimum, trade_penalty=annual_cost)
    elif policy.method == "RISK_BUDGET":
        if feasible.exposure == 0 or np.any(moments.daily_vol < 1e-10):
            raise AllocationUnavailable("零仓位或零波动标的无法承担正风险预算。")
        selected = risk_budget(feasible, cov, budgets)
        if moments.weighted_risk(selected[:n])[2] is None:
            raise AllocationUnavailable("可行组合波动接近零，风险贡献无法分解。")

    def metrics(weights):
        vol, _, shares = moments.weighted_risk(weights)
        gross = float(sum(abs(weights - current)))
        cash = float(np.clip(1 - weights.sum(), 0, 1))
        return dict(weights=weights.tolist(), cash=cash, annualReturn=float(weights @ mu),
                    annualVol=vol, riskShares=shares.tolist() if shares is not None else None,
                    turnover=(gross + abs(cash - (1 - sum(current)))) / 2,
                    cost=gross * policy.costBps / 10000)
    target = metrics(selected[:n])
    active = []
    for i, w in enumerate(target["weights"]):
        if abs(w - policy.cap) < 1e-6:
            active.append(dict(kind="CAP", index=i))
    if policy.sectorCap is not None:
        for sector in sorted(set(sectors)):
            amount = sum(w for w, group in zip(target["weights"], sectors) if group == sector)
            if abs(amount - policy.sectorCap) < 1e-6:
                active.append(dict(kind="SECTOR", sector=sector))
    if abs(target["turnover"] - policy.maxTurnover) < 1e-6:
        active.append(dict(kind="TURNOVER"))
    frontier = []
    seed = minimum
    levels = np.linspace(low_return, high_return, 13 if high_return > low_return + 1e-8 else 1) if with_frontier else []
    for r in levels:
        seed = for_return(r, seed)
        w = seed[:n]
        frontier.append(dict(annualReturn=float(w @ mu), annualVol=moments.weighted_risk(w)[0]))
    return dict(reference=metrics(current), target=target, frontier=frontier, active=active,
                budgets=budgets.tolist(), correlation=[[moments.correlation(i, j) for j in range(n)] for i in range(n)])


def rebalance_weights(reference, current, covariance, momentum, sectors, policy, aversion, penalty, tilt_cap, *, industry_caps=None):
    """Tracking-error utility in weight space with annual variance and L1 trading friction."""
    reference, current = np.asarray(reference), np.asarray(current)
    covariance = np.asarray(covariance) * TRADING_YEAR
    feasible = FeasiblePortfolio(current, policy, sectors, flexible_cash=True, industry_caps=industry_caps)
    tilt = LinearConstraint(np.r_[momentum, np.zeros(len(current))], -tilt_cap, tilt_cap)

    def objective(w):
        distance = w - reference
        marginal = covariance @ w
        return (distance @ distance + aversion * (w @ marginal)) / 2, distance + aversion * marginal

    return feasible.minimize(objective, feasible.initial, [tilt], trade_penalty=penalty)[:len(current)]
