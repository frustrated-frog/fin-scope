from datetime import date

import numpy as np
import pytest

from finscope_market_data import financial_statistics
from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import account_risk, strategy_basket
from finscope_market_data.portfolio_statistics import PortfolioMoments


def test_stock_strategy_and_account_share_the_same_observed_risk():
    day = date(2026, 11, 2)
    levels = np.ones(3)
    weights = np.array([0.3, 0.3, 0.2])  # remaining 20% in cash
    series = [{}, {}, {}]
    curve = [dict(day=str(day), legs=levels.tolist(), nav=1.0)]
    returns = np.random.default_rng(17).normal(0, 0.01, (21, 3))
    for row in returns:
        following = next_session(day)
        for column, value in zip(series, row):
            column[following] = day, value
        levels *= 1 + row
        curve.append(dict(day=str(following), legs=levels.tolist(), nav=float(np.mean(levels))))
        day = following

    pair = financial_statistics.pair_analysis(*series[:2], window=5)
    sleeves = [dict(version=i, initial=1 / 3) for i in range(3)]
    basket = strategy_basket.diagnostics(curve, sleeves)
    assert basket["dailySamples"] == pair["n"] == len(returns)
    assert basket["pairs"][0]["rho"] == pytest.approx(pair["correlation"])
    rows = [dict(code=str(i), weight=weight) for i, weight in enumerate(weights)]
    account = account_risk.factor_risk(rows, series, series[0])
    assert account["annualVol"] == pytest.approx(np.std(returns @ weights, ddof=1) * np.sqrt(252))
    assert sum(row["riskShare"] for row in rows) == pytest.approx(1)
    assert sum(row["marginalVol"] * row["weight"] for row in rows) == pytest.approx(account["annualVol"])


def test_return_intervals_must_share_both_dates_including_for_benchmark():
    sample = {day: (day - 1, day / 1000) for day in range(1, 24)}
    other = sample | {10: (8, 0.08)}
    benchmark = sample | {5: (3, 0.05)}
    rows = [dict(code="A", weight=0.5), dict(code="B", weight=0.5)]
    account = account_risk.factor_risk(rows, [sample, other], benchmark)
    assert account["days"] == 22 and account["marketDays"] == 21
    assert financial_statistics.pair_analysis(sample, other, 5)["n"] == 22
    assert financial_statistics.regression(sample, benchmark, 0)["n"] == 22


def test_zero_risk_and_singular_samples_need_no_inverse():
    model = PortfolioMoments([[0.01, -0.01, 0], [-0.02, 0.02, 0], [0.03, -0.03, 0]])
    assert model.correlation(0, 1) == pytest.approx(-1)
    assert model.correlation(0, 2) is None
    for weights in ([0, 0, 0], [0.5, 0.5, 0]):
        annual, marginal, shares = model.weighted_risk(weights)
        assert annual == pytest.approx(0) and marginal is None and shares is None


@pytest.mark.parametrize("matrix", [[], [[0.1]], [[], []], [[0.1], [np.nan]]])
def test_invalid_sample_is_rejected(matrix):
    with pytest.raises(ValueError):
        PortfolioMoments(matrix)


@pytest.mark.parametrize("weights", [[], [1, 0], [np.inf]])
def test_weights_must_match_the_finite_sample_columns(weights):
    with pytest.raises(ValueError):
        PortfolioMoments([[0], [0.1]]).weighted_risk(weights)
