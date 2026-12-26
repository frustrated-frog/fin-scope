from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import income_audit as audit, income_protocol as spec, replay


def one_part():
    accounts = {rule: {scenario: dict(net=.05, pending=0) for scenario in replay.CASES}
                for rule in spec.RULES}
    row = dict(signal="2020-01-31", start="2020-02-03", end="2021-01-29", references={"510300": .01},
               accounts=accounts, kind="year", issues={"counts": {"unresolved": 0}})
    return dict(launches=[row], signals=[dict(scoreDigest="a")])


def test_account_differences_include_every_scenario_and_require_the_same_fund_path():
    before = one_part()
    after = deepcopy(before)
    after["signals"][0]["scoreDigest"] = "b"
    after["launches"][0]["accounts"]["INCOME"]["larger"].update(net=.06, pending=2)
    before["launches"][0]["issues"]["counts"]["unresolved"] = 3
    result = audit.differences(before, after)
    assert result["scores"] == result["changed"] == result["pendingAfter"] == 1
    assert result["pendingBefore"] == 0 and result["unresolvedBefore"] == 3
    assert result["original"] == {k: .05 for k in spec.RULES}
    after["launches"][0]["references"]["510300"] = -.05
    with pytest.raises(ValueError, match="参照"):
        audit.differences(before, after)


def test_effects_have_primary_minus_comparison_sign_and_measure_actual_replacements():
    day = "2017-07-31"
    book = dict(curve=[dict(day=day, equity=10000, receivable=0)], contributions=[{}], capital=10000,
                selections=[dict(day="2017-06-30", targets=["600000"])])
    original = {rule: {"base": deepcopy(book)} for rule in spec.RULES}
    revised = deepcopy(original)
    target = revised["BALANCED"]["base"]
    target["curve"][0]["equity"] = 10120
    target["contributions"][0] = {"600001": 120}
    target["selections"][0]["targets"] = ["600001"]
    result = audit.attribution(original, revised)
    assert result["changes"]["BALANCED"] == 1 and not result["changes"]["RAW"]
    assert all(item["full"]["added"] == item["full"]["net"] == .012 for item in result["effects"].values())
    target["selections"][0]["day"] = day
    with pytest.raises(ValueError, match="信号日期"):
        audit.attribution(original, revised)
