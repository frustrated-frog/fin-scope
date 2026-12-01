from collections import defaultdict
from datetime import date, timedelta

import numpy as np
import pytest

from finscope_market_data.paper import portfolio_factor_model as model
from finscope_market_data.paper.desk_replay import StudyQuery


def test_dated_factor_covariance_and_euler_contributions_reconcile():
    rng = np.random.default_rng(5)
    days = [date(2026, 10, 12) + timedelta(days=i) for i in range(42)]
    days = [str(d) for d in days if d.weekday() < 5]
    codes = list("ABCDEF")
    sectors = dict(zip(codes, ["电子"] * 3 + ["银行"] * 3))
    prices = np.full(6, 10.0)
    closes = {}
    for day in days:
        prices *= (
            1
            + rng.normal(0, 0.008)
            + np.repeat(rng.normal(0, 0.01, 2), 3)
            + rng.normal(0, 0.005, 6)
        )
        closes[day] = dict(zip(codes, prices.copy()))
    q = StudyQuery(mode="portfolio", version=1, riskDays=10, riskModel="FACTOR_V1")
    args = (codes, set(codes), sectors, closes, defaultdict(set), days[-2], q)
    cov, tilt, fit = model.fit(*args)
    assert fit["used"] == "FACTOR_V1"
    assert set(fit["groups"]) == {"industry", "market", "style"}
    assert np.linalg.eigvalsh([list(row.values()) for row in cov.values()]).min() > 0
    risk = model.estimate({"A": 0.4, "B": 0.3}, cov, tilt, fit)
    assert sum(risk["sources"].values()) == pytest.approx(risk["vol"])
    assert sum(risk["contributions"].values()) == pytest.approx(1)
    assert model.estimate({}, cov, tilt, fit)["vol"] == 0
    assert model.estimate({"unpriced": 1}, cov, tilt, fit)["vol"] is None
    closes[days[-1]] = dict.fromkeys(codes, 100000.0)
    assert model.fit(*args) == (cov, tilt, fit)
    small_cov, _, small = model.fit(codes, {"A", "B"}, *args[2:])
    assert small["used"] == "SHRINK_V1" and small["reason"] and small_cov != cov
