import numpy as np
import pandas as pd
import pytest
from finscope_market_data import cross_section_pricing as cs


def test_risk_prices_recovered_from_lagged_stock_betas_with_missing_stock():
    rng = np.random.default_rng(18)
    x = rng.normal(0,.01,(40,6))
    beta = rng.normal(size=(6,30))
    price = rng.normal(0,.01,6)
    y = x@beta+.001
    y[0,2] = np.nan
    n, fitted = cs.daily_premia(x,y, .003+price@beta)
    assert n == 29 and list(fitted.values()) == pytest.approx(price)
    assert cs.daily_premia(x*0,y,price@beta)[1] is None


def test_sort_freezes_size_and_style_ranks_before_observing_returns():
    data = pd.DataFrame({"cap":range(1,28),"pb":[3,2,1]*9,"roe":range(27),
                         "relative_momentum_20":range(27),"volatility_20":range(27)})
    outcomes = dict(enumerate([.01,.02,.05]*9))
    del outcomes[2]
    matrix = cs.conditional_sort(data,outcomes)["value"]
    assert matrix[0][2] == [.05,.05]
    assert matrix[2][0] == [.01]*3
    samples=[dict(prices=dict.fromkeys(cs.KEYS,float(i))) for i in range(20)]
    result=cs.summarize_premia(samples)["size"]
    assert result["mean"] == 9.5 and result["se"]>0
