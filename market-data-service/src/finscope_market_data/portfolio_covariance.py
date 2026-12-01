"""Dated stock covariance estimates measured in daily squared returns."""
from datetime import date
from statistics import fmean, pstdev

import numpy as np
from sklearn.covariance import LedoitWolf

from . import factor_library
from .cross_section_pricing import standard_design
from .forecast.trading_calendar import previous_session
from .pricing_factors import KEYS
from .research_panel import stock_key, valid_bar

MODELS = ("SAMPLE", "EWMA", "LEDOIT_WOLF", "STYLE6_V1")
EWMA_DECAY = 0.94


def sessions(day, window):
    days = [date.fromisoformat(day)]
    for _ in range(window):
        prior = previous_session(days[-1])
        if prior is None:
            return []
        days.append(prior)
    return [str(d) for d in reversed(days)]


def estimate_matrix(returns, model):
    if model == "EWMA":
        weights = EWMA_DECAY ** np.arange(len(returns)-1, -1, -1)
        weights /= weights.sum()
        centered = returns - weights @ returns
        return (centered.T * weights) @ centered / (1 - weights @ weights), {"decay": EWMA_DECAY}
    if model == "LEDOIT_WOLF":
        estimate = LedoitWolf(store_precision=False).fit(returns)
        return estimate.covariance_, {"shrinkage": float(estimate.shrinkage_)}
    if model == "SAMPLE":
        return np.atleast_2d(np.cov(returns, rowvar=False, ddof=1)), {}
    raise ValueError("未知的协方差模型")


def style_matrix(root, days, returns, names):
    saved = factor_library.read(root, days[1], days[-1])
    selected = []
    for prior, day in zip(days, days[1:]):
        row = saved.get(day)
        if not row or row["prior"] != prior or any(row["values"].get(k) is None for k in KEYS):
            return None, {"reason": "窗口内缺少完整且日期相邻的六因子收益。"}
        selected.append([row["values"][key] for key in KEYS])
    factors = np.asarray(selected)
    design = standard_design(factors) if len(factors) >= 20 else None
    if design is None:
        return None, {"reason": "六因子模型需要至少 20 个交易日，且六列因子须能分别估计。"}
    x, scale = design
    coefficients = np.linalg.lstsq(x, returns, rcond=None)[0]
    loadings = (coefficients[1:] / scale[:, None]).T
    residuals = returns - x @ coefficients
    specific = (residuals ** 2).sum(axis=0) / (len(x) - x.shape[1])
    factor_cov = np.cov(factors, rowvar=False, ddof=1)
    matrix = loadings @ factor_cov @ loadings.T + np.diag(specific)
    return matrix, dict(groups=list(KEYS), factorCov=factor_cov.tolist(), factorVersion=factor_library.VERSION,
                        loading=dict(zip(names, loadings.tolist())), specific=dict(zip(names, specific.tolist())))


def fit(codes, pool, day, window, model, root, store):
    meta = dict(requested=model, used=model, day=day, window=window, observations=0, members=0)
    if model == "STYLE6_V1":
        meta["factorVersion"] = factor_library.VERSION
    days = sessions(day, window)
    if not days or store is None:
        return {}, {}, meta | {"reason": "所选日期缺少交易日历或复权行情库。"}
    symbols = {c: stock_key(c) for c in set(codes) | set(pool)}
    histories = store.research_prices({s for s in symbols.values() if s}, days[0], day)
    names, changes, recent = [], [], {}
    for c, symbol in sorted(symbols.items()):
        history = histories.get(symbol, {})
        bars = [history.get(d) for d in days]
        if c in pool and all(valid_bar(b, False) for b in bars[-6:]):
            recent[c] = bars[-1][1] / bars[-6][1] - 1
        if c in codes and all(valid_bar(b, False) for b in bars):
            close = np.array([b[1] for b in bars])
            series = close[1:] / close[:-1] - 1
            if np.std(series) > 1e-12:
                names.append(c)
                changes.append(series)
    tilt = {}
    if len(recent) >= 2:
        mean, std = fmean(recent.values()), pstdev(recent.values())
        tilt = {c: (v-mean)/std if std else 0. for c,v in recent.items()}
    meta.update(first=days[1], members=len(names))
    if not names:
        return {}, tilt, meta | {"reason": "没有股票具备完整的复权收益窗口。"}
    returns = np.column_stack(changes)
    if model == "STYLE6_V1":
        matrix, extras = style_matrix(root, days, returns, names)
    else:
        matrix, extras = estimate_matrix(returns, model)
    meta.update(extras)
    if matrix is None:
        return {}, tilt, meta
    meta["observations"] = len(returns)
    return {c: dict(zip(names, row)) for c, row in zip(names, matrix.tolist())}, tilt, meta
