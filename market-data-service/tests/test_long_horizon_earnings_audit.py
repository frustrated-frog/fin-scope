import numpy as np
import pytest

from finscope_market_data.long_horizon import earnings_audit as audit, earnings_inputs as inputs
from finscope_market_data.long_horizon import earnings_signals as model, quality_scores, signals


def test_rank_reconstruction_counts_ties_and_preserves_neutral_missing_values():
    assert audit.ranks([1, None, 1, 4, 2]) == [1/6, .5, 1/6, 1, 2/3]
    assert audit.ranks([None, 1]) == [.5, .5]
    assert audit.ranks([None, None]) == [.5, .5]


def test_slowing_decline_is_not_counted_as_positive_growth():
    data = [dict(a=(4, 2, -1)), dict(a=(3, 2, -1)), dict(a=(1, 2, -1))]
    a, g, level = audit.changes("a", data)
    assert a == 2 and g == -2 and level == -4
    values = dict(a=[a, None], g=[g, None], i=[.75, None], levels=[level, None], common=[True, False],
                  group=["A", None])
    result = audit.seats([0, 1], values)
    assert result == dict(size=2, common=1, valued=1, rising=0, losses=1, fast=1, fallingFast=1,
                          peers=1, meanPeer=.75, industries=1, largest=1)
    assert audit.seats([1], values)["meanPeer"] is None


@pytest.mark.parametrize("day", ["2022-12-28", "2025-01-27"])
def test_separate_scalar_calculation_checks_both_vintages_and_all_ten_scores(day):
    rng = np.random.default_rng(702)
    codes = np.array([str(i) for i in range(47)])
    anchor = np.datetime64(day[:7])
    dates = [str(anchor - np.timedelta64(i, "M")) + "-27" for i in range(9, 0, -1)] + [day]
    ratios = {d: {c: [20, 1, rng.normal()] for c in codes[:-1]} for d in dates}
    sectors = {d: {code: int(code) % n + 1 for code in codes[:-2]}
               for d, n in [("2021-06-15", 3), ("2022-12-27", 2)]}
    inputs_at_close = inputs.Inputs(dates, ratios, sectors)
    sample = signals.Sample(codes, np.ones(47), rng.normal(size=(60, 47)), rng.uniform(1, 2, (20, 47)), np.ones(47))
    original = quality_scores.Section(sample, {}, {model.BASE: rng.uniform(size=47)}, frozenset(),
                                     dict(day=day, scoreDigest="input"))
    expected = model.section(original, inputs_at_close).audit
    subset = {model.PRIMARY: dict(day=day, targets=codes[1:21].tolist()),
              model.BASE: dict(day=day, targets=codes[10:30].tolist())}
    result = audit.selections(original, inputs_at_close, expected, subset)
    assert result["overlap"] == 11 and result["DUAL"]["common"] == 20
    with pytest.raises(ValueError, match="逐股复核"):
        audit.reconstruct(original, inputs_at_close, dict(expected, digest="other"))
    subset[model.BASE]["targets"][0] = "200"
    with pytest.raises(ValueError, match="股票池"):
        audit.selections(original, inputs_at_close, expected, subset)
