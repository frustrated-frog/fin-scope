"""Sample moments for stock and strategy portfolios, in daily simple-return units."""

from math import sqrt

import numpy as np


TRADING_YEAR = 252


def common_return_days(first, *others):
    """Match both ends of each return interval, including across gaps in coverage."""
    return sorted(
        day for day, (prior, _) in first.items()
        if all(day in series and series[day][0] == prior for series in others)
    )


class PortfolioMoments:
    """Columns are assets, rows are common observed intervals, cash has zero risk."""

    def __init__(self, daily_returns):
        matrix = np.asarray(daily_returns, dtype=float)
        if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[1] == 0:
            raise ValueError("组合统计至少需要两个共同收益区间和一个资产")
        if not np.isfinite(matrix).all():
            raise ValueError("组合统计需要完整且有限的共同收益样本")
        self.mean = matrix.mean(axis=0)
        self.covariance = np.atleast_2d(np.cov(matrix, rowvar=False, ddof=1))
        self.daily_vol = np.sqrt(self.covariance.diagonal())
        self._varies = np.ptp(matrix, axis=0) >= 1e-14

    def correlation(self, left, right):
        if not (self._varies[left] and self._varies[right]):
            return None
        rho = self.covariance[left, right] / (self.daily_vol[left] * self.daily_vol[right])
        return float(np.clip(rho, -1, 1))

    def weighted_risk(self, weights):
        """Weights are fractions of total equity. Retain cash and signed hedge contributions."""
        weights = np.asarray(weights, dtype=float)
        if weights.shape != self.mean.shape or not np.isfinite(weights).all():
            raise ValueError("资金权重须与收益列一一对应且为有限数值")
        marginal_cov = self.covariance @ weights
        variance = max(0.0, float(weights @ marginal_cov))
        annual_vol = sqrt(TRADING_YEAR * variance)
        if variance <= 1e-18:
            return annual_vol, None, None
        return annual_vol, marginal_cov * sqrt(TRADING_YEAR / variance), weights * marginal_cov / variance
