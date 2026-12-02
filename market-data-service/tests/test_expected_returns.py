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


def test_selected_means_costs_and_uncertainty_change_allocation():
    from finscope_market_data.portfolio_allocation import allocate, AllocationPolicy
    rng = np.random.default_rng(2)
    y = rng.normal(size=(80,2)) * [.009,.03]
    policy = AllocationPolicy(method="MAX_UTILITY", cap=.9)
    args = (y, [.5,.5], [1,1], [None,None])
    config = ForecastPolicy(horizon=5, aversion=1)
    def weights(mu,options):
        return np.array(allocate(*args, options, annual_mean=mu, forecast=config)["target"]["weights"])
    assert weights([.1,0],policy)[0] > weights([0,.1],policy)[0]
    assert weights([.1,0],policy.model_copy(update={"costBps":100})) == pytest.approx([.5,.5],abs=1e-6)
    assert weights([0,.1],policy.model_copy(update={"method":"ROBUST_UTILITY"}))[1] < weights([0,.1],policy)[1]


def test_factor_selection_requires_matching_intervals_and_cutoff(tmp_path):
    from finscope_market_data.factor_library import publish
    from finscope_market_data.expected_returns import factor_sample, KEYS
    rows = [dict(formed=d,day=d,prior=p,values=dict.fromkeys(KEYS,.01)) for d,p in [
        ("2026-11-23","2026-11-20"),("2026-11-24","2026-11-23"),("2026-11-25","2026-11-24")]]
    publish(tmp_path,rows,"1")
    indices,x = factor_sample(tmp_path,[("2026-11-20","2026-11-23"),("2026-11-20","2026-11-24")])
    assert indices == [0] and x.shape == (1,6)


def test_market_cap_prior_uses_only_the_requested_close_and_requires_all_stock_values(tmp_path):
    from contextlib import closing
    import sqlite3
    from finscope_market_data.expected_returns import cap_weights
    from finscope_market_data.research_archive import DB_NAME

    keys = ["SZ:000001", "SH:600000"]
    with closing(sqlite3.connect(tmp_path / DB_NAME)) as db, db:
        db.execute("CREATE TABLE valuation(day TEXT, code TEXT, cap REAL)")
        db.executemany("INSERT INTO valuation VALUES(?,?,?)", [
            ("2026-11-23", "000001", 1), ("2026-11-23", "600000", 3),
            ("2026-11-24", "000001", 8)])
    assert cap_weights(tmp_path, keys, "2026-11-23") == pytest.approx([.25, .75])
    assert cap_weights(tmp_path, keys, "2026-11-24") is None
    assert cap_weights(tmp_path, ["SH:000001", "SH:600000"], "2026-11-23") is None


def test_dated_views_replace_without_lookahead_or_revival():
    from finscope_market_data.paper.investment_mandate import active_views
    def view(start, end):
        return dict(asset="A", periodReturn=.02, confidence=.5,
                    formedAt=start+"T14:00", effective=start, expires=end)
    a,b = ForecastPolicy(views=[view("2026-10-01","2026-12-31"),view("2026-11-01","2026-11-30")]).views
    for day, expected in [("2026-09-30",[]),("2026-10-01",[a]),("2026-11-30",[b]),("2026-12-01",[])]:
        assert active_views([b,a],["A"],day) == expected
    with pytest.raises(ValueError):
        ForecastPolicy(views=[dict(view("2026-11-01","2026-11-30"), formedAt="2026-11-01T16:00")])
