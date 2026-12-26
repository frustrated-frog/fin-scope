from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices as prices


def samples():
    days = ["2019-12-30", "2019-12-31", "2020-01-02"]
    values = dict(day=np.array([*days, days[0], days[2]], dtype="datetime64[D]"),
                  code=np.array([1, 1, 1, 600000, 600000]),
                  close=np.array([10, 10., 5., 20., 21.]),
                  opening=np.array([10., 10., 5., 21., 20.]),
                  risk=np.array([-1, 0, 1, 0, 0]), volume=np.array([100, 0, 100, 900, 800]),
                  amount=np.array([1000, 0, 500, 18000, 17000]))
    factors = dict(day=np.array(["2019-01-01", "2020-01-02", "2020-01-03", "2020-01-03"], dtype="datetime64[D]"),
                   code=np.array([1, 1, 1, 600000]), back_factor=np.array([1., 2., 4., 10.]))
    return values, factors, {}, days


def test_prices_do_not_use_the_next_factor_or_confuse_suspended_prices_with_opening_prints():
    values, factors, exits, days = samples()
    labels, bars, counts = prices.panel(values, factors, exits, days)
    assert labels == ["000001", "600000"]
    assert list(bars["previous"][:, 0]) == [0., 10., 5.]
    assert list(bars["opening"][:, 0]) == [10., 0., 5.]
    assert list(bars["risk"][:, 0]) == [True, False, True]
    assert list(bars["ex"][:, 0]) == [False, False, True]
    assert bars["previous"][2, 1] == 20 and not bars["close"][1, 1]
    assert counts["noPriorFactor"] == 2 and counts["unknownRisk"] == 1 and counts["traded"] == 4
    changed = deepcopy(factors)
    changed["back_factor"][2:] = [77., 88.]
    assert prices.panel(values, changed, exits, days)[1].tobytes() == bars.tobytes()


def test_bad_keys_inconsistent_status_and_unexpected_calendar_fail_closed(tmp_path):
    values, factors, _, days = samples()
    with pytest.raises(ValueError, match="日期"):
        prices.panel(values, factors, {}, days[:-1])
    with pytest.raises(ValueError, match="退出后"):
        prices.panel(values, factors, {"000001": days[2]}, days)
    factors["day"][2] = factors["day"][1]
    with pytest.raises(ValueError, match="重复"):
        prices.panel(values, factors, {}, days)
    with pytest.raises(ValueError, match="原始文件"):
        prices.local_files(tmp_path)
    with pytest.raises(ValueError, match="早期行情"):
        prices.metadata(tmp_path)


def test_overlap_rejects_reduced_or_misaligned_primary_coverage():
    meta = {"sessions": 81, "minimum": .98, "shared": 50000, "opening": 5, "close": 2}
    prices.check(range(4200), {"minActive": 3100}, meta)
    for changed in [dict(sessions=80), dict(minimum=.92), dict(close=1200)]:
        with pytest.raises(ValueError, match="差异"):
            prices.check(range(4200), {"minActive": 3100}, dict(meta, **changed))
