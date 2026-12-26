from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import quality_inputs as inputs, quality_scores as qc

DAY = "2021-12-31"
PERIODS = inputs.periods(DAY)
MONTHS = ("2021-11-30", "2020-11-30", "2021-10-29", "2020-10-30")


def example(codes=("600519",)):
    result = {}
    sales = [150, 200, 100, 150, 90]
    profit = [10, 35, 5, -10, 15]
    cash = [50, 20, 30]
    for i, period in enumerate(PERIODS):
        meta = [str(int(period[:4]) + 1) + "-01-20", "2021-02-03", "通用"]
        result["income", period] = {code: [*meta, sales[i], profit[i]] for code in codes}
        if i < 3:
            result["cash", period] = {code: [*meta, cash[i]] for code in codes}
    for i, month in enumerate(MONTHS):
        # Recent pair has different share counts/valuations and negative profits and cash.
        row = ([100, 2, -5, -10], [75, 3, 5, None], [200, 4, 10, 5], [200, 5, 10, 5])[i]
        result["ratios", month] = {code: list(row) for code in codes}
    return result


def test_disclosed_uses_five_income_and_three_cash_periods_with_consistent_sign():
    values, stamp = qc.disclosed(example(), "600519", DAY, PERIODS)
    assert stamp == "2021-02-03"
    # Current sales/profit/cash 250,40,40. Prior sales/profit 160,-20.
    assert values == pytest.approx([90/160, 60/160, 40/250, 40/250])
    assert qc.factors(1, -1, -1, 0, 2) is None
    assert qc.factors(-1, -1, -1, 1, 2) is None


@pytest.mark.parametrize(("kind", "i", "column", "value", "cause"), [
    ("income", 4, 0, DAY, "later"), ("income", 2, 1, "2022-01-01", "later"),
    ("cash", 1, 1, DAY, "later"), ("cash", 1, 1, None, "noDate"),
    ("income", 0, 0, "2019-09-30", "noDate"), ("income", 0, 2, "保险", "scope"),
    ("cash", 2, 3, None, "noAmount"), ("income", 2, 3, 600, "invalidSales"),
])
def test_restatement_dates_including_same_day_are_never_backdated(kind, i, column, value, cause):
    source = example()
    source[kind, PERIODS[i]]["600519"][column] = value
    assert qc.disclosed(source, "600519", DAY, PERIODS) == (None, cause)


def test_estimates_use_each_month_cap_and_prevent_a_zero_or_stale_ratio_from_contributing():
    source = example()
    assert qc.estimates(source, "600519", *MONTHS[:2]) == pytest.approx([1., -35/25, -.4, -.2])
    assert qc.estimates(source, "600519", *MONTHS[2:]) == pytest.approx([.25, 0., .4, .8])
    for idx, field in [(0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1), (1, 2)]:
        source = example()
        source["ratios", MONTHS[idx]]["600519"][field] = 0
        assert qc.estimates(source, "600519", *MONTHS[:2]) is None
    with pytest.raises(ValueError, match="错位"):
        qc.components(["600519"], DAY, example(), (DAY, *MONTHS[1:]))


def test_no_cash_score_shares_same_mask_and_excluded_securities_keep_neutral_marks():
    codes = np.array(["600519", "300001", "688001", "000004", "000005"])
    data = example(codes[:4])
    data["cash", PERIODS[0]]["300001"][3] = -15
    data["ratios", MONTHS[2]].pop("688001")
    data["income", PERIODS[-1]]["000004"][1] = "2022-01-01"
    raw, mask, audit = qc.components(codes, DAY, data, MONTHS)
    assert mask.tolist() == [True, True, False, False, False]
    assert audit["matched"] == 2 and not audit["sufficient"]
    assert audit["reasons"] == dict(noEstimate=1, later=1, noReport=1)
    base = dict(L1=np.full(5, .2), EP_ONLY=np.full(5, .8))
    scores = qc.combine(raw, base)
    assert tuple(scores) == qc.RULES
    assert scores["REPORT"][0] > scores["REPORT"][1]
    assert scores["NO_CASH"][0] == scores["NO_CASH"][1]
    assert scores["DIRECT"][0] == pytest.approx((.2 + .625) / 2)
    for key, values in scores.items():
        expected = .35 if key == "DIRECT" else .7
        assert values[2:] == pytest.approx([expected] * 3)


def test_signal_scores_are_unchanged_by_future_data_and_coverage_threshold_is_inclusive(monkeypatch):
    codes = np.array([str(600000 + i) for i in range(200)])
    frame = SimpleNamespace(codes=codes)
    monkeypatch.setattr(qc.starts, "monthly_scores", lambda *_: (
        frame, {}, dict(L1=np.full(200, .2), EP_ONLY=np.full(200, .6))))
    tape = SimpleNamespace(days=[""] * 60 + [DAY, "2022-01-04"], index=[100] * 60 + [90, 85])
    data = example(codes[:100])
    first = qc.section(tape, 60, data, MONTHS)
    assert first.audit["sufficient"] and first.audit["market60"] == pytest.approx(-.1)
    tape.index[61] = 150
    data["income", "2022-03-31"] = {codes[0]: ["2022-04-05", "2022-04-05", "通用", 55, 3]}
    data["ratios", DAY] = {codes[0]: [100, 1, 1, 1]}
    assert qc.section(tape, 60, data, MONTHS).audit == first.audit
    del data["cash", PERIODS[0]][codes[0]]
    assert not qc.section(tape, 60, data, MONTHS).audit["sufficient"]
