"""Daily time-series factor exposures. All inputs and risk shares use decimal units."""

from dataclasses import dataclass
from datetime import date, datetime, time
from math import expm1, isfinite, log1p, sqrt
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np

from .portfolio_statistics import TRADING_YEAR, common_return_days

SHANGHAI = ZoneInfo("Asia/Shanghai")
BENCHMARK = "SH:000300"


@dataclass(frozen=True)
class FactorReturn:
    prior: date
    value: float
    available_at: datetime


@dataclass(frozen=True)
class DailyFactorSeries:
    key: str
    name: str
    version: str
    source: str
    basis: Literal["RAW_RETURN", "EXCESS_RETURN"]
    observations: dict[date, FactorReturn]


def market_factor(returns, source=None):
    return DailyFactorSeries(
        "CSI300_MARKET", "沪深300市场", "1", source or "本地沪深300收盘行情", "RAW_RETURN",
        {end: FactorReturn(prior, value, datetime.combine(end, time(15), SHANGHAI))
         for end, (prior, value) in returns.items()},
    )


def close_cutoff(day):
    return min(datetime.combine(day, time.max, SHANGHAI), datetime.now(SHANGHAI))


def fit_excess_returns(y, x):
    """OLS with intercept on an already aligned, finite excess-return matrix."""
    centered = x - x.mean(axis=0)
    scale = centered.std(axis=0)
    if np.any(np.ptp(x, axis=0) < 1e-14):
        return "CONSTANT_FACTOR", None
    normalized = centered / scale
    target = y - y.mean()
    coefficients, _, rank, singular = np.linalg.lstsq(normalized, target, rcond=None)
    if rank < x.shape[1] or singular[0] > singular[-1] * 1e8:
        return "COLLINEAR", None
    beta = coefficients / scale
    fitted = centered @ beta
    residual = target - fitted
    sum_squares = float(target @ target)
    varies = np.ptp(y) >= 1e-14
    explained = float(np.clip(fitted @ fitted / sum_squares, 0, 1)) if varies else None
    contributions = beta * (centered.T @ fitted) / sum_squares if varies else None
    annualize = sqrt(TRADING_YEAR / (len(y) - 1))
    return "READY", dict(
        betas=beta.tolist(), annualAlpha=float((y.mean() - x.mean(axis=0) @ beta) * TRADING_YEAR),
        rSquared=explained, residualShare=1 - explained if varies else None,
        varianceShares=contributions.tolist() if varies else [None] * len(beta),
        totalVol=float(np.linalg.norm(target) * annualize),
        systematicVol=float(np.linalg.norm(fitted) * annualize),
        residualVol=float(np.linalg.norm(residual) * annualize),
    )


def regress_intervals(subject, samples, bases, annual_rf, minimum):
    """Fit returns that have already passed the caller's availability checks."""
    days = common_return_days(subject, *samples)
    required = max(minimum, len(samples) + 2)
    result = dict(state="INSUFFICIENT_DATA", minimum=required, subjectDays=len(subject), n=len(days),
                  first=str(subject[days[0]][0]) if days else None, last=str(days[-1]) if days else None, risk=None)
    if len(days) >= required:
        rf = expm1(log1p(annual_rf) / TRADING_YEAR)
        x = np.array([[s[d][1] for s in samples] for d in days], dtype=float)
        x -= [rf if basis == "RAW_RETURN" else 0. for basis in bases]
        y = np.array([subject[d][1] - rf for d in days])
        result["state"], result["risk"] = fit_excess_returns(y, x)
    return result


def factor_report(asset, factors, cutoff, annual_rf=0., minimum=20):
    if not factors or len({f.key for f in factors}) != len(factors):
        raise ValueError("模型需要一组标识唯一的日频风险因子")
    if cutoff.utcoffset() is None or not isfinite(annual_rf) or annual_rf <= -1:
        raise ValueError("需要带时区的截止时间和有效的无风险年利率")
    last_close = cutoff.astimezone(SHANGHAI)
    subject = {d: (prior, v) for d, (prior, v) in asset.items()
               if prior < d and datetime.combine(d, time(15), SHANGHAI) <= last_close and isfinite(v)}
    samples, columns = [], []
    for factor in factors:
        if factor.basis not in ("RAW_RETURN", "EXCESS_RETURN"):
            raise ValueError("风险因子须注明原始收益或超额收益口径")
        sample = {d: (point.prior, point.value) for d, point in factor.observations.items()
                  if d in subject and point.available_at <= cutoff and isfinite(point.value)}
        samples.append(sample)
        columns.append(dict(key=factor.key, name=factor.name, source=factor.source, version=factor.version,
                            basis=factor.basis, frequency="DAILY", matched=len(common_return_days(subject, sample)),
                            beta=None, varianceShare=None))
    report = regress_intervals(subject, samples, [f.basis for f in factors], annual_rf, minimum)
    report.update(modelVersion="daily-ols-v1", asOf=cutoff.isoformat(), annualRiskFree=annual_rf, factors=columns)
    risk = report["risk"]
    if risk is not None:
        for column, beta, share in zip(columns, risk.pop("betas"), risk.pop("varianceShares")):
            column.update(beta=beta, varianceShare=share)
    return report
