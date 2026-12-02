"""Annual arithmetic return estimates from dated daily observations. Cash earns zero in the allocation book."""
from contextlib import closing
from datetime import date, datetime, time
import sqlite3
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import factor_library
from .cross_section_pricing import standard_design
from .portfolio_statistics import TRADING_YEAR
from .pricing_factors import KEYS
from .research_archive import DB_NAME
from .research_panel import stock_key


class InvestmentView(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    asset: str = Field(min_length=1, max_length=20)
    relativeTo: str | None = Field(default=None, min_length=1, max_length=20)
    periodReturn: float = Field(ge=-1, le=2)
    confidence: float = Field(ge=0, le=1)
    formedAt: str | None = None
    effective: str | None = None
    expires: str | None = None

    @model_validator(mode="after")
    def dates(self):
        dates = (self.formedAt, self.effective, self.expires)
        if all(x is None for x in dates):
            return self
        if not all(dates):
            raise ValueError("请填写观点形成时间、生效日和最后有效日")
        formed = datetime.fromisoformat(self.formedAt)
        first, last = date.fromisoformat(self.effective), date.fromisoformat(self.expires)
        if formed.tzinfo or formed > datetime.combine(first, time(15)) or first > last:
            raise ValueError("观点须在生效日北京时间收盘前形成，最后有效日须在生效日或之后")
        self.formedAt = formed.isoformat()
        self.effective, self.expires = str(first), str(last)
        return self


class ForecastPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    model: Literal["HISTORICAL", "SHRUNK", "FACTOR", "BLACK_LITTERMAN"] = "HISTORICAL"
    prior: Literal["REFERENCE", "MARKET_CAP"] = "REFERENCE"
    horizon: int = Field(default=63, ge=1, le=252)
    aversion: float = Field(default=3, gt=0, le=50)
    uncertainty: float = Field(default=1, ge=0, le=5)
    views: list[InvestmentView] = Field(default_factory=list, max_length=8)


def factor_sample(root, intervals):
    rows = factor_library.read(root, intervals[0][1], intervals[-1][1])
    indices, factors = [], []
    for i, (prior, day) in enumerate(intervals):
        row = rows.get(str(day))
        if row and row["prior"] == str(prior) and all(row["values"].get(k) is not None for k in KEYS):
            indices.append(i)
            factors.append([row["values"][k] for k in KEYS])
    return indices, np.asarray(factors, dtype=float)


def cap_weights(root, keys, day):
    path = root / DB_NAME
    if not path.exists() or any(stock_key(k[3:]) != k for k in keys):
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='valuation'").fetchone():
            return None
        slots = ",".join("?" for _ in keys)
        values = dict(db.execute(f"SELECT code,cap FROM valuation WHERE day=? AND code IN ({slots})",
                                 [str(day), *(k[3:] for k in keys)]))
    caps = np.array([values.get(k[3:]) for k in keys], dtype=float)
    if not np.isfinite(caps).all() or min(caps) <= 0:
        return None
    return caps / caps.sum()


def black_litterman(cov, prior, keys, policy):
    """Independent view errors with Idzorek confidence. The common tau cancels for posterior means."""
    directions, targets, noise = [], [], []
    for view in policy.views:
        if view.confidence == 0:
            continue
        row = np.zeros(len(keys))
        row[keys.index(view.asset)] = 1
        if view.relativeTo:
            row[keys.index(view.relativeTo)] -= 1
        variance = float(row @ cov @ row)
        if variance <= 1e-15:
            raise ValueError("观点组合缺少可估计的收益波动。")
        directions.append(row)
        targets.append(view.periodReturn * TRADING_YEAR / policy.horizon)
        noise.append(variance * (1 - view.confidence) / view.confidence)
    if not directions:
        return prior.copy()
    p = np.array(directions)
    lhs = p @ cov @ p.T + np.diag(noise)
    gap = np.asarray(targets) - p @ prior
    step = np.linalg.lstsq(lhs, gap, rcond=1e-12)[0]
    if not np.allclose(lhs @ step, gap, atol=1e-9):
        raise ValueError("观点之间存在不相容的确定性约束。请调整观点或置信度。")
    return prior + cov @ p.T @ step


def estimates(matrix, factors, keys, reference, risk_free, policy, market_weights=None, *, daily_cov=None):
    y = np.asarray(matrix)
    n = len(y)
    mu = y.mean(axis=0) * TRADING_YEAR
    sample = np.atleast_2d(np.cov(y.T, ddof=1))
    deviations = mu - mu.mean()
    # Expected squared noise of cross-sectionally demeaned sample means, in annual units.
    noise = max(0., np.trace(sample) - len(keys)*sample.mean()) * TRADING_YEAR**2 / n
    spread = deviations @ deviations
    shrink = min(1., noise / spread) if spread > 1e-18 else 1.
    results = {
        "HISTORICAL": dict(annual=mu.tolist()),
        "SHRUNK": dict(annual=(mu - shrink * deviations).tolist(), shrinkage=float(shrink)),
    }
    design = standard_design(factors) if len(factors) == n and n >= 20 else None
    if design is None:
        results["FACTOR"] = dict(reason="同期完整六因子样本不足 20 日，或因子间无法独立估计。")
    else:
        x, scale = design
        betas = (np.linalg.lstsq(x, y, rcond=None)[0][1:]/scale[:,None]).T
        premia = factors.mean(axis=0) * TRADING_YEAR
        premia[0] -= risk_free
        annual = risk_free + betas @ premia
        results["FACTOR"] = dict(annual=annual.tolist(), premia=dict(zip(KEYS, premia.tolist())),
                                 loadings=betas.tolist(), version=factor_library.VERSION)
    weights = np.array(reference) if policy.prior == "REFERENCE" else market_weights
    if weights is None or np.sum(weights) <= 0:
        results["BLACK_LITTERMAN"] = dict(reason="缺少共同收盘日的市值，或参考组合全部为现金；请选择有权重的先验。")
    else:
        weights = weights/np.sum(weights)
        cov = (sample if daily_cov is None else daily_cov) * TRADING_YEAR
        prior = risk_free + policy.aversion * cov @ weights
        try:
            posterior = black_litterman(cov, prior, keys, policy)
            results["BLACK_LITTERMAN"] = dict(annual=posterior.tolist(), prior=prior.tolist(), weights=weights.tolist())
        except ValueError as error:
            results["BLACK_LITTERMAN"] = dict(reason=str(error))
    return results
