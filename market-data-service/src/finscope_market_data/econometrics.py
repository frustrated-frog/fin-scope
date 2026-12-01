"""Time-series diagnostics and walk-forward volatility estimates on contiguous return intervals."""
import warnings

import numpy as np
from arch import arch_model
from statsmodels.tsa.stattools import acf, adfuller, coint, kpss, pacf

from .portfolio_statistics import TRADING_YEAR, common_return_days

FORECAST_DAYS = 5
FIT_MIN = 60
REFIT_EVERY = 20


def segments(series, days):
    runs = []
    for day in days:
        if not runs or series[day][0] != runs[-1][-1]:
            runs.append([])
        runs[-1].append(day)
    return runs


def finite(value):
    return float(value) if np.isfinite(value) else None


def diagnostic(label, values, function):
    n = len(values)
    row = dict(test=label, n=n, statistic=None, p=None, bound=None)
    if n < 30 or np.ptp(values) < 1e-10:
        return row
    try:
        with warnings.catch_warnings(record=True) as notices:
            warnings.simplefilter("always")
            stat, pval = function(values)[:2]
        row.update(statistic=finite(stat), p=finite(pval))
        if row["statistic"] is None:
            row["p"] = None
        if label == "KPSS" and notices:
            row["bound"] = "≥" if pval == .1 else "≤" if pval == .01 else None
    except (ValueError, np.linalg.LinAlgError, FloatingPointError):
        pass
    return row


def volatility_path(days, returns, window):
    """At close t forecast mean daily variance on t+1..t+5. Refit using past data only."""
    rows = []
    params, variances = {}, {}
    ewma = None
    for i, (day, r) in enumerate(zip(days, returns)):
        n = i + 1
        if n == window:
            ewma = float(np.mean(returns[:n] ** 2))
        elif ewma is not None:
            ewma = .94 * ewma + .06 * r * r
        fits_due = n >= FIT_MIN and (n - FIT_MIN) % REFIT_EVERY == 0
        estimates = {}
        for label, q in (("arch", 0), ("garch", 1)):
            if fits_due:
                history = returns[max(0, n-252):n] * 100
                params.pop(label, None)
                if np.std(history) > 1e-7:
                    try:
                        fit = arch_model(history, mean="Zero", p=1, q=q, rescale=False).fit(
                            disp="off", show_warning=False, options={"maxiter": 150})
                        if fit.convergence_flag == 0:
                            omega, alpha = fit.params["omega"] / 10000, fit.params["alpha[1]"]
                            beta = fit.params.get("beta[1]", 0.)
                            params[label] = omega, alpha, beta
                            variances[label] = (fit.conditional_volatility[-1] / 100) ** 2
                    except (ValueError, np.linalg.LinAlgError, FloatingPointError):
                        pass
            if label in params:
                omega, alpha, beta = params[label]
                one = omega + alpha * r*r + beta * variances[label]
                variances[label] = one
                predictions = [one]
                for _ in range(1, FORECAST_DAYS):
                    predictions.append(omega + (alpha + beta) * predictions[-1])
                estimates[label] = finite(np.sqrt(TRADING_YEAR * np.mean(predictions)))
        future = returns[n:n+FORECAST_DAYS]
        rows.append(dict(day=str(day),
                         realized=float(np.sqrt(TRADING_YEAR * np.mean(future**2))) if len(future) == FORECAST_DAYS else None,
                         rolling=float(np.std(returns[n-window:n], ddof=1)*np.sqrt(TRADING_YEAR)) if n >= window else None,
                         ewma=finite(np.sqrt(ewma * TRADING_YEAR)) if ewma is not None else None,
                         arch=estimates.get("arch"), garch=estimates.get("garch")))
    return rows


def pair_diagnostics(left, right, window):
    dates = common_return_days(left, right)
    runs = segments(left, dates)
    rolling = []
    for run in runs:
        a, b = (np.array([series[d][1] for d in run]) for series in (left, right))
        for i, day in enumerate(run):
            beta, intercept = None, None
            if i+1 >= window:
                x, y = b[i+1-window:i+1], a[i+1-window:i+1]
                if np.ptp(x) > 1e-10:
                    beta, intercept = np.polyfit(x, y, 1).tolist()
            rolling.append(dict(day=str(day), beta=beta, intercept=intercept))
    last = runs[-1] if runs else []
    # Cumulated log returns recover log-price levels up to an additive constant.
    levels = [np.r_[0., np.cumsum(np.log1p([s[d][1] for d in last]))] for s in (left, right)]
    test = diagnostic("Engle–Granger", levels[0], lambda a: coint(a, levels[1], trend="c", autolag="aic"))
    test["start"] = str(left[last[0]][0]) if last else None
    test["end"] = str(last[-1]) if last else None
    return rolling, test


def analyze(left, right, window):
    runs = segments(left, sorted(left))
    path = []
    for run in runs:
        path.extend(volatility_path(run, np.array([left[d][1] for d in run]), window))
    run = runs[-1] if runs else []
    r = np.array([left[d][1] for d in run])
    levels = np.r_[0., np.cumsum(np.log1p(r))]
    tests = [dict(series=name, **diagnostic(label, values, method))
             for name, values in (("logPrice", levels), ("return", r))
             for label, method in (("ADF", adfuller), ("KPSS", kpss))]
    autocorrelation = []
    for name, sample in (("return", r), ("squared", r*r)):
        if len(sample) >= 8 and np.ptp(sample) > 1e-12:
            lags = min(20, len(sample)//2 - 1)
            rho = acf(sample, nlags=lags, fft=False)
            try:
                partial = pacf(sample, nlags=lags, method="ywm")
            except np.linalg.LinAlgError:
                partial = np.full(lags + 1, np.nan)
            autocorrelation.extend(dict(series=name, lag=i, acf=finite(rho[i]), pacf=finite(partial[i]))
                                   for i in range(1, lags+1))
    rolling, cointegration = pair_diagnostics(left, right, window)
    # All error scores compare precisely the same forecast origins.
    models = ("rolling", "ewma", "arch", "garch")
    comparable = [p for p in path if all(p[m] is not None for m in (*models, "realized"))]
    errors = {m: float(np.mean([abs(p[m]-p["realized"]) for p in comparable])) if comparable else None for m in models}
    return dict(volatility=path, horizon=FORECAST_DAYS, comparable=len(comparable), mae=errors,
                contiguous=len(run), first=str(run[0]) if run else None, last=str(run[-1]) if run else None,
                autocorrelation=autocorrelation, tests=tests, cointegration=cointegration, regression=rolling)
