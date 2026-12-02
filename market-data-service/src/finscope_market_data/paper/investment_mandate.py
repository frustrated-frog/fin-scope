"""Forecast and optimize a saved portfolio at a dated close, with explicit future trading stages."""
from pathlib import Path
from typing import Literal

import numpy as np
from scipy.optimize import LinearConstraint, NonlinearConstraint, minimize
from scipy.linalg import block_diag
from pydantic import BaseModel, ConfigDict, Field

from .. import expected_returns, portfolio_covariance as pc
from ..expected_returns import ForecastPolicy
from ..portfolio_allocation import AllocationPolicy, AllocationUnavailable, FeasiblePortfolio
from ..research_panel import stock_key, valid_bar
from . import portfolio_evaluation as ev
from .engine import MIN_COMMISSION


class InvestmentMandate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    forecast: ForecastPolicy = Field(default_factory=ForecastPolicy)
    objective: Literal["MIN_VARIANCE", "MAX_SHARPE", "MAX_UTILITY", "ROBUST_UTILITY", "TWO_PERIOD"] = "MAX_UTILITY"
    costs: Literal["LINEAR", "LOT", "IMPACT"] = "LINEAR"
    feeBps: float = Field(default=10, ge=0, le=500)
    riskFree: float = Field(default=0, ge=0, le=.25)
    stockCycle: Literal["DAILY","WEEKLY"] = "DAILY"


def active_views(views, keys, day):
    latest = {}
    for v in views:
        if not v.effective or day < v.effective:
            continue
        pair = (v.asset, v.relativeTo)
        previous = latest.get(pair)
        if previous is None or (v.effective, v.formedAt) >= (previous.effective, previous.formedAt):
            latest[pair] = v
    return [v for v in latest.values() if day <= v.expires and v.asset in keys
            and (not v.relativeTo or v.relativeTo in keys)]


def forecast_at(policy, keys, reference, covariance, day, window, closes, actions, path, store):
    if not keys:
        return dict(annual={}, samples=0)
    dates = pc.sessions(day, window)
    root = Path(path).parent
    if not dates or not set(keys) <= covariance.keys():
        return dict(reason="风险模型缺少所选股票的共同协方差")
    if store is not None and hasattr(store, "research_prices"):
        symbols = {k: stock_key(k) for k in keys}
        history = store.research_prices({v for v in symbols.values() if v}, dates[0], day)
        columns = []
        for k in keys:
            bars = [history.get(symbols[k], {}).get(d) for d in dates]
            columns.append([b[1] for b in bars] if all(valid_bar(b, False) for b in bars) else [])
    else:
        columns = [ev.price_window(k, dates, closes, actions) if all(d in closes for d in dates) else [] for k in keys]
    if not all(columns):
        return dict(reason="缺少共同的完整收盘价格窗口")
    prices = np.asarray(columns).T
    matrix = prices[1:]/prices[:-1]-1
    intervals = list(zip(dates, dates[1:]))
    _, factors = expected_returns.factor_sample(root, intervals)
    valid_views = active_views(policy.forecast.views, keys, day)
    params = policy.forecast.model_copy(update={"views":valid_views})
    caps = expected_returns.cap_weights(root, [stock_key(k) or k for k in keys], day) if params.prior == "MARKET_CAP" else None
    daily_cov = np.array([[covariance[c][k] for k in keys] for c in keys])
    models = expected_returns.estimates(matrix, factors, keys, reference, policy.riskFree, params, caps, daily_cov=daily_cov)
    selected = models[params.model]
    if "annual" not in selected:
        return dict(reason=selected["reason"], samples=len(matrix))
    return dict(annual=dict(zip(keys, selected["annual"])), samples=len(matrix), activeViews=len(valid_views),
                prior=selected.get("prior"), model=params.model, through=day)


def optimize(context, spec, baseline, actual):
    mandate = spec.investment
    forecast = context.get("forecast") or {}
    keys = sorted(context["raw"])
    if not keys:
        return {}, None
    if "annual" not in forecast or any(k not in forecast["annual"] for k in keys):
        raise AllocationUnavailable(forecast.get("reason") or "该日没有归档预期收益")
    q = spec.policy
    w0 = np.array([actual.get(k, 0.) for k in keys])
    mu = np.array([forecast["annual"][k] for k in keys])
    cov = 252*np.array([[context["covariance"][k][j] for j in keys] for k in keys])
    exposure = sum(baseline.values())
    policy = AllocationPolicy(cap=q.stockCap, cash=max(0., 1-exposure), sectorCap=q.industryCap)
    feasible = FeasiblePortfolio(w0, policy, [context["sectors"][k] for k in keys], industry_caps=q.industryCaps)
    n = len(keys)
    two = mandate.objective == "TWO_PERIOD"
    periods = 2 if two else 1
    duration = mandate.forecast.horizon / (252*periods)
    fee = np.full(n, mandate.feeBps/10000)
    impact = np.zeros(n)
    for i, k in enumerate(keys):
        row = context["rows"][k]
        if mandate.costs in ("LOT", "IMPACT"):
            lot = 200 if k.startswith(("688","689")) else 100
            fee[i] = max(fee[i], MIN_COMMISSION/max(1., row["price"]*lot))
        if mandate.costs == "IMPACT":
            amount = (row["dailyVolume"] or 0)*row["price"]
            if amount <= 0:
                raise AllocationUnavailable("缺少成交量，不能估计流动性冲击")
            impact[i] = q.impactBps/10000 * np.sqrt(context["equity"]/amount)
    # Each stage carries holdings and absolute trades. Stage two trades from stage one, not today's book.
    a = block_diag(*([feasible.a]*periods))
    b = np.tile(feasible.b, periods)
    if two:
        offset = len(feasible.b)
        a[offset:offset+n,:n] = -np.eye(n)
        a[offset+n:offset+2*n,:n] = np.eye(n)
        b[offset:offset+2*n] = 0.
    total = block_diag(*([feasible.total[None,:]]*periods))
    constraints = [LinearConstraint(a, -np.inf,b), LinearConstraint(total, exposure, exposure)]
    tilt = np.array([context["tilt"][k] for k in keys])
    for t in range(periods):
        vector = np.zeros(2*n*periods)
        vector[t*2*n:t*2*n+n] = tilt
        constraints.append(LinearConstraint(vector, -q.momentumCap, q.momentumCap))
        for bound in context.get("memberLimits", {}).values():
            exposure_row = np.zeros(2*n*periods)
            exposure_row[t*2*n:t*2*n+n] = [bound["fractions"].get(k, 0.) for k in keys]
            constraints.append(LinearConstraint(exposure_row, -np.inf, bound["limit"]))
    stage_weights = [slice(t*2*n,t*2*n+n) for t in range(periods)]
    def stage_variance(x):
        return np.array([x[idx] @ cov @ x[idx] for idx in stage_weights])
    def variance_jacobian(x):
        gradient = np.zeros((periods,len(x)))
        for t, idx in enumerate(stage_weights):
            gradient[t,idx] = 2 * cov @ x[idx]
        return gradient
    constraints.append(NonlinearConstraint(stage_variance,-np.inf,q.riskCap**2,jac=variance_jacobian))

    def loss(x):
        value = 0.
        grad = np.zeros_like(x)
        for t in range(periods):
            j = 2*n*t
            w, trade = x[j:j+n], x[j+n:j+2*n]
            var = max(0., w @ cov @ w)
            vol = np.sqrt(max(1e-16,var))
            premium = w @ mu - mandate.riskFree
            marginal = cov @ w
            if mandate.objective == "MIN_VARIANCE":
                obj, slope = var, 2*marginal
            elif mandate.objective == "MAX_SHARPE":
                obj, slope = -premium/vol, -mu/vol + premium*marginal/vol**3
            else:
                risk = mandate.forecast.aversion
                radius = (mandate.forecast.uncertainty * np.sqrt(252/forecast["samples"])
                          if mandate.objective == "ROBUST_UTILITY" else 0.)
                obj, slope = -w @ mu + risk*var/2 + radius*vol, -mu + (risk+radius/vol)*marginal
            root = np.sqrt(np.maximum(trade, 0.))
            value += duration*obj + (fee + impact*root) @ trade
            grad[j:j+n] = duration*slope
            grad[j+n:j+2*n] = fee + 1.5*impact*root
        return value, grad
    seed = np.array([baseline[k] for k in keys])
    start = np.r_[seed, np.abs(seed-w0)]
    if two:
        start = np.r_[start, seed, np.zeros(n)]
    result = minimize(loss, start, jac=True, method="SLSQP", bounds=feasible.bounds*periods,
                      constraints=constraints, options=dict(maxiter=250,ftol=1e-11))
    if not result.success or not np.isfinite(result.x).all():
        raise AllocationUnavailable("在该日的行业、仓位与风险约束下未能求解")
    stages = []
    for t in range(periods):
        w = np.maximum(result.x[2*n*t:2*n*t+n],0)
        if mandate.objective == "MAX_SHARPE" and w@mu <= mandate.riskFree:
            raise AllocationUnavailable("当前约束下未得到正的预期超额收益")
        vol = float(np.sqrt(max(0., w@cov@w)))
        if vol > q.riskCap + 1e-7:
            raise AllocationUnavailable("目标未满足当日年化波动上限")
        stages.append(dict(zip(keys,w.tolist())))
    return stages[0], stages
