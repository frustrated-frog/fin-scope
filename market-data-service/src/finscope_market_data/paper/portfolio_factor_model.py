"""Dated equity factor covariance for construction and execution (daily return units)."""

from pathlib import Path

import numpy as np

from .. import portfolio_covariance

from . import portfolio_evaluation as ev


def fit(codes, pool, sectors, closes, actions, day, query, path=None, store=None):
    """Model today's universe and classifications with prices available by this close."""
    window = query.riskDays
    if query.riskModel in portfolio_covariance.MODELS:
        root = Path(path).parent if path is not None else None
        return portfolio_covariance.fit(codes, pool, day, window, query.riskModel, root, store)
    sample, tilt = ev.risk_inputs(codes, pool, closes, actions, day, window)
    meta = dict(requested=query.riskModel, used="SHRINK_V1", window=window, day=day)
    if query.riskModel == "SHRINK_V1":
        return sample, tilt, meta
    dates = ev.session_window(closes, day, window + 1)
    extended = ev.session_window(closes, day, window + 6)
    prices = {
        c: ev.price_window(c, dates, closes, actions) for c in set(pool) | set(codes)
    }
    members = sorted(c for c in pool if len(set(prices[c])) > 1)
    names = sorted(sample)
    meta["members"] = len(members)
    if len(members) < 4 or not names:
        meta["reason"] = (
            "多因子估计需要至少四只具有完整收益的池内股票和可估计的持仓或目标。"
        )
        return sample, tilt, meta

    universe = sorted(set(members) | set(names))
    idx = {c: i for i, c in enumerate(universe)}
    pool_idx = [idx[c] for c in members]
    name_idx = [idx[c] for c in names]
    prices_matrix = np.array([prices[c] for c in universe])
    returns = prices_matrix[:, 1:] / prices_matrix[:, :-1] - 1
    market = returns[pool_idx].mean(axis=0)
    factors, groups = [market], ["market"]
    columns = [np.ones(len(universe))]
    residual = returns - market
    # A singleton's own return cannot identify an independent industry portfolio.
    industries = np.array([sectors[c] for c in universe])
    buckets = np.full(len(universe), -1)
    for sector in sorted(set(industries[pool_idx]) - {ev.UNKNOWN}):
        mask = industries == sector
        group_idx = [i for i in pool_idx if mask[i]]
        if 2 <= len(group_idx) <= len(members) - 2:
            premium = residual[group_idx].mean(axis=0)
            residual[mask] -= premium
            buckets[mask] = len(factors)
            factors.append(premium)
            groups.append("industry")
            columns.append(mask.astype(float))

    history = [ev.price_window(c, extended, closes, actions) for c in universe]
    if all(history):
        close = np.array(history)
        # Column t is the five-session signal known immediately BEFORE return t.
        momentum = close[:, 5:] / close[:, :-5] - 1
        for bucket in set(buckets):
            mask = buckets == bucket
            peers = [i for i in pool_idx if mask[i]]
            if peers:
                momentum[mask] -= momentum[peers].mean(axis=0)
        spread = momentum[pool_idx].std(axis=0)
        if np.all(spread > 1e-10):
            z = momentum / spread
            premium = (z[pool_idx, :-1] * residual[pool_idx]).mean(axis=0)
            residual -= z[:, :-1] * premium
            factors.append(premium)
            groups.append("style")
            columns.append(z[:, -1])

    loading = np.column_stack(columns)[name_idx]
    factor_cov = np.atleast_2d(np.cov(factors, ddof=1))
    specific = residual[name_idx].var(axis=1, ddof=1)
    # A 10% pull toward the diagonal sample variance regularizes short windows.
    specific = 0.9 * specific + 0.1 * returns[name_idx].var(axis=1, ddof=1)
    factor_cov *= 0.9
    covariance = loading @ factor_cov @ loading.T + np.diag(specific)
    meta.update(
        used="FACTOR_V1",
        groups=groups,
        factorCov=factor_cov.tolist(),
        loading=dict(zip(names, loading.tolist())),
        specific=dict(zip(names, specific.tolist())),
    )
    return (
        {c: dict(zip(names, row)) for c, row in zip(names, covariance.tolist())},
        tilt,
        meta,
    )


def description(model, cov=None, current=None, proposed=None):
    extra = {}
    if model["used"] == "STYLE6_V1" and "factorCov" in model:
        extra["factorCov"] = model["factorCov"]
    if cov and model["used"] in portfolio_covariance.MODELS:
        weights = {c: max((current or {}).get(c, 0), (proposed or {}).get(c, 0)) for c in cov}
        names = sorted((c for c in weights if weights[c] > 0), key=lambda c: (-weights[c], c))[:8]
        if names:
            extra["stockCov"] = dict(codes=names, values=[[cov[c][j] for j in names] for c in names])
    return extra | {
        k: v
        for k, v in model.items()
        if k not in ("factorCov", "loading", "specific", "groups")
    } | {"components": list(dict.fromkeys(model.get("groups", [])))}


def estimate(weights, cov, tilt, model):
    result = ev.risk(weights, cov, tilt)
    if "loading" not in model or result["vol"] is None:
        return result
    names = list(model["loading"])
    w = np.array([weights.get(c, 0) for c in names])
    exposure = w @ np.array([model["loading"][c] for c in names])
    if model["used"] == "STYLE6_V1":
        result["exposure"] = dict(zip(model["groups"], exposure.tolist()))
    systematic = exposure * (np.asarray(model["factorCov"]) @ exposure)
    amounts = {
        "specific": float(
            sum(w[i] ** 2 * model["specific"][c] for i, c in enumerate(names))
        )
    }
    for key, value in zip(model["groups"], systematic):
        amounts[key] = amounts.get(key, 0) + float(value)
    # Euler contributions to annualized volatility sum to the reported volatility.
    vol = result["vol"]
    result["sources"] = {k: v * 252 / vol if vol else 0 for k, v in amounts.items()}
    return result
