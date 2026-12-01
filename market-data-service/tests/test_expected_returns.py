import numpy as np
import pytest

from finscope_market_data.expected_returns import estimates, ForecastPolicy, InvestmentView, black_litterman


def test_forecasts_on_common_sample_exclude_regression_intercept():
    rng = np.random.default_rng(131)
    x = rng.normal(.0004, .009, (80,6))
    beta = rng.normal(size=(6,3))
    y = x @ beta + .002
    keys = ["a","b","c"]
    result = estimates(y, x, keys, [.4,.3,.3], 0, ForecastPolicy())
    assert result["HISTORICAL"]["annual"] == pytest.approx(y.mean(axis=0)*252)
    assert result["FACTOR"]["annual"] == pytest.approx(252*x.mean(axis=0) @ beta)
    assert np.std(result["SHRUNK"]["annual"]) <= np.std(result["HISTORICAL"]["annual"])
    assert result["BLACK_LITTERMAN"]["annual"] == result["BLACK_LITTERMAN"]["prior"]
    missing = estimates(y, [], keys, [0,0,0], 0, ForecastPolicy())
    assert missing["BLACK_LITTERMAN"]["reason"] and missing["FACTOR"]["reason"]


@pytest.mark.parametrize("relative",[None,"B"])
@pytest.mark.parametrize("confidence",[0,.5,1])
def test_bl_matches_confidence_and_horizon(relative, confidence):
    cov = np.array([[.03,.01],[.01,.05]])
    prior = np.array([.05,.06])
    view = InvestmentView(asset="A",relativeTo=relative,periodReturn=.04,confidence=confidence)
    policy = ForecastPolicy(views=[view],horizon=63)
    after = black_litterman(cov,prior,["A","B"],policy)
    p = np.array([1, -1 if relative else 0])
    assert p @ after == pytest.approx((1-confidence)*(p @ prior)+confidence*.16)


def test_inconsistent_certain_views_rejected():
    policy=ForecastPolicy(views=[dict(asset="A", periodReturn=r, confidence=1) for r in [.02,.03]])
    with pytest.raises(ValueError, match="不相容"):
        black_litterman(np.eye(2),np.zeros(2),["A","B"],policy)
