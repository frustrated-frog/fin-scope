"""Comparable nested OLS fits and capital-weighted linking of daily return contributions."""
import numpy as np

from .pricing_factors import KEYS
from .risk_factors import fit_excess_returns
from .portfolio_statistics import TRADING_YEAR

MINIMUM = 20


def fit(points, keys, rf, minimum=MINIMUM):
    result = dict(n=len(points), minimum=minimum, state="INSUFFICIENT_DATA", beta=None, alpha=None, r2=None)
    if len(points) < minimum:
        return result
    y = np.array([p["actual"] - rf for p in points])
    x = np.array([[p["values"][key] for key in keys] for p in points])
    state, risk = fit_excess_returns(y, x)
    result["state"] = state
    if risk:
        result.update(beta=dict(zip(keys, risk["betas"])), alpha=risk["annualAlpha"]/TRADING_YEAR,
                      r2=risk["rSquared"])
    return result


def effects(fitted, values, rf):
    return dict(cashRate=rf, alpha=fitted["alpha"],
                **{key: fitted["beta"][key] * values[key] for key in fitted["beta"]})


def attribute(p, parts):
    expected = sum(parts.values())
    p.update(fitted=expected, parts={**parts, "residual": p["actual"] - expected})


def interval(points):
    if not points:
        return None
    wealth = 1.
    sums = {}
    fitted_wealth = 1.
    for p in points:
        for k, v in p["parts"].items():
            sums[k] = sums.get(k, 0.) + wealth * v
        wealth *= 1 + p["actual"]
        fitted_wealth *= 1 + p["fitted"]
    return dict(start=points[0]["prior"], end=points[-1]["day"], n=len(points),
                actual=wealth-1, fitted=fitted_wealth-1, contributions=sums,
                minHoldingCoverage=min((p["coverage"] for p in points if p.get("coverage") is not None), default=None))


def periods(points):
    # A missing valuation cannot be silently bridged in a cumulative account P&L.
    runs = []
    for p in points:
        if p.get("parts") is None:
            continue
        if not runs or p["prior"] != runs[-1][-1]["day"]:
            runs.append([])
        runs[-1].append(p)
    worst, worst_loss = [], 0.
    for run in runs:
        peak = wealth = 1.
        peak_index = 0
        for i, p in enumerate(run):
            wealth *= 1+p["actual"]
            if wealth >= peak:
                peak, peak_index = wealth, i+1
            elif wealth/peak - 1 < worst_loss:
                worst, worst_loss = run[peak_index:i+1], wealth/peak - 1
    return dict(latest=interval(runs[-1]) if runs else None, drawdown=interval(worst))


def study(curve, subject, start, rf, window, holdings=None, prices=None):
    points = []
    common = []
    for row in curve:
        day = row["day"]
        if day < start:
            continue
        value = subject.get(day)
        actual = value[1] if value and value[0] == row["prior"] else None
        p = dict(day=day, prior=row["prior"], actual=actual, fitted=None, parts=None,
                 rolling=None, coverage=None, values=row["values"])
        points.append(p)
        if actual is not None and all(v is not None for v in row["values"].values()):
            common.append(p)
            if len(common) >= window:
                p["rolling"] = fit(common[-window:], KEYS, rf, window)["beta"]
    market = fit(common, ["market"], rf)
    multi = fit(common, KEYS, rf)
    method = "REGRESSION"
    if multi["beta"] is not None:
        for p in common:
            attribute(p, effects(multi, p["values"], rf))
    elif holdings is not None:
        method = "HOLDINGS"
        for p in common:
            weights = holdings.get(p["prior"])
            if weights is None:
                continue
            parts = {k: 0. for k in ("cashRate", "alpha", *KEYS)}
            exposure = {k: 0. for k in KEYS}
            covered = 0.
            for code, weight in weights.items():
                samples = prices.get(code, {})
                history = [dict(actual=samples[r["day"]], values=r["values"])
                           for r in curve if r["day"] <= p["prior"] and r["day"] in samples
                           and all(v is not None for v in r["values"].values())]
                model = fit(history[-window:], KEYS, rf, window)
                if model["beta"] is not None:
                    for k,v in effects(model, p["values"], rf).items():
                        parts[k] += weight*v
                    for key in KEYS:
                        exposure[key] += weight * model["beta"][key]
                    covered += weight
            p["coverage"] = covered/sum(weights.values()) if weights and sum(weights.values()) > 0 else 1.
            if covered > 0 or not weights:
                p["holdingBeta"] = exposure
                attribute(p, parts)
    return dict(market=market, multi=multi, method=method, series=points, periods=periods(points))
