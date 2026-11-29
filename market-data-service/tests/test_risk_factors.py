from datetime import date, datetime, time, timedelta

import numpy as np
import pytest

from finscope_market_data import risk_factors as model


def inputs():
    rng = np.random.default_rng(2026)
    days = [date(2025, 1, 1) + timedelta(days=i) for i in range(81)]
    market, style, noise = rng.normal(0, .01, (3, 80))
    style += .6 * market
    rf = (1.04 ** (1 / 252) - 1)
    # Remove the sample projection of the noise to get known OLS coefficients.
    x = np.column_stack((np.ones(80), market, style))
    residual = noise - x @ np.linalg.lstsq(x, noise, rcond=None)[0]
    target = .0001 + 1.3 * (market - rf) - .2 * style + residual + rf

    def sample(values):
        return {d: (p, float(v)) for p, d, v in zip(days, days[1:], values)}

    m = model.market_factor(sample(market))
    s = model.DailyFactorSeries("TEST", "样本因子", "v1", "测试", "EXCESS_RETURN", {
        d: model.FactorReturn(p, v, m.observations[d].available_at) for d, (p, v) in sample(style).items()})
    return sample(target), m, s, model.close_cutoff(days[-1])


def test_correlated_factors_reconstruct_variance_and_keep_signed_contributions():
    target, market, style, cutoff = inputs()
    rep = model.factor_report(target, [market, style], cutoff, .04)
    risk = rep["risk"]
    assert [f["beta"] for f in rep["factors"]] == pytest.approx([1.3, -.2])
    assert risk["annualAlpha"] == pytest.approx(.0001 * 252)
    shares = [f["varianceShare"] for f in rep["factors"]]
    assert shares[1] < 0 and sum(shares) == pytest.approx(risk["rSquared"])
    assert risk["rSquared"] + risk["residualShare"] == pytest.approx(1)
    assert risk["totalVol"]**2 == pytest.approx(risk["systematicVol"]**2 + risk["residualVol"]**2)


def test_interval_availability_and_minimum_coverage_are_joint_requirements():
    target, market, style, cutoff = inputs()
    a, b, c = sorted(target)[-3:]
    p = style.observations[a]
    style.observations[a] = model.FactorReturn(p.prior, p.value, cutoff + timedelta(seconds=1))
    target[b] = target[a]
    intraday = datetime.combine(c, time(14), model.SHANGHAI)
    report = model.factor_report(target, [market, style], intraday, minimum=79)
    assert report["n"] == 77 and report["subjectDays"] == 79
    assert report["last"] < str(a) and report["risk"] is None
    assert report["state"] == "INSUFFICIENT_DATA" and report["factors"][0]["matched"] == 78


def test_singular_zero_and_flat_returns_do_not_create_risk_shares():
    target, market, style, cutoff = inputs()
    twin = model.DailyFactorSeries("OTHER", "其他", "1", "test", market.basis, market.observations)
    assert model.factor_report(target, [market, twin], cutoff)["state"] == "COLLINEAR"
    flat = {d: (p, .01) for d, (p, _) in target.items()}
    assert model.factor_report(target, [model.market_factor(flat)], cutoff)["state"] == "CONSTANT_FACTOR"
    report = model.factor_report(flat, [market, style], cutoff)
    assert report["risk"]["rSquared"] is None and report["risk"]["residualShare"] is None
    assert report["factors"][0]["beta"] == pytest.approx(0)
