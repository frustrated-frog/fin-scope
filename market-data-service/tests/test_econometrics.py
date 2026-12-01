from datetime import date, timedelta

import numpy as np
import pytest

from finscope_market_data.econometrics import analyze, volatility_path


def test_volatility_forecast_is_unchanged_by_future_shocks():
    r = np.random.default_rng(11).normal(0, .01, 100)
    days = list(range(len(r)))
    original = volatility_path(days, r, 10)
    r[80:] += .07
    modified = volatility_path(days, r, 10)
    for model in ("rolling", "ewma", "arch", "garch"):
        assert original[79][model] is not None
        assert original[79][model] == pytest.approx(modified[79][model])
    assert modified[79]["realized"] != original[79]["realized"]
    assert original[-1]["realized"] is None


def test_diagnostics_only_join_contiguous_intervals():
    first = date(2026, 1, 1)
    rng = np.random.default_rng(1)
    x = {first+timedelta(days=i): (first+timedelta(days=i-1), rng.normal(0,.01)) for i in range(1,109) if i != 60}
    pair = {d: (p, 2*v) for d, (p,v) in x.items()}
    a = analyze(x, pair, 10)
    assert a["contiguous"] == 48
    assert a["tests"][0]["n"] == 49
    assert a["regression"][-1]["beta"] == pytest.approx(.5)
    assert a["volatility"][59]["rolling"] is None
    assert a["volatility"][58]["realized"] is None
    assert a["volatility"][-1]["garch"] is None
