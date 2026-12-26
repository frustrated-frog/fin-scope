from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import income_archive, income_evidence, income_protocol as spec, replay


def test_all_eras_share_one_holm_family_and_degenerate_comparisons_are_reserved():
    parts = {}
    count = 0
    for name, (_, _, _, months) in spec.SPANS.items():
        tests = {}
        for rule, other in spec.pairs(name):
            count += 1
            tests[rule + "-" + other] = dict(months=months, block=3, iterations=10000, p=.001 * count)
        parts[name] = dict(comparison=dict(tests=tests, months=months))
    tests["BALANCED-QUIET"]["p"] = None
    adjusted = income_evidence.adjusted(parts)
    assert len(adjusted) == 18 and adjusted["latest", "BALANCED-QUIET"] is None
    assert adjusted["past", "BALANCED-510880"] == pytest.approx(.018)
    assert adjusted["middle", "BALANCED-512890"] == pytest.approx(.007 * 12)
    assert adjusted["latest", "BALANCED-512890"] == pytest.approx(.009 * 10)
    tests["BALANCED-QUIET"]["block"] = 4
    with pytest.raises(ValueError, match="重采样"):
        income_evidence.adjusted(parts)
    tests.pop("BALANCED-QUIET")
    with pytest.raises(ValueError, match="固定比较"):
        income_evidence.adjusted(parts)


def fixture():
    rows = []
    for n in range(4):
        group = {name: {case: dict(net=.2, pending=0, drawdown=-.08) for case in replay.CASES}
                 for name in spec.RULES}
        if n == 1:
            group["BALANCED"]["base"]["net"] = -.10
        rows.append(dict(accounts=group, references={"510300": .07, "510880": .11}))
    nav = {k: [100, 90, 120] for k in (*spec.RULES, "510880", "510300")}
    signals = [dict(complete=100, eligible=170, payers=20, missing=0)]
    years = [dict(omitted={k: .2 for k in nav})]
    return rows, signals, nav, years


def test_missing_data_or_one_failed_cash_condition_prevents_an_upgrade():
    items = fixture()
    summary = income_evidence.summary("past", *items)
    assert summary["passed"] and summary["rolling"]["BALANCED"]["base"]["losses"] == 1
    assert summary["rolling"]["BALANCED"]["base"]["wins"]["510880"] == 2
    assert summary["rolling"]["INCOME"]["base"]["wins"]["BALANCED"] == 1
    for update in (lambda r: r[0][0]["accounts"]["BALANCED"]["friction"].update(net=.1),
                   lambda r: r[0][1]["accounts"]["BALANCED"]["smaller"].update(pending=1),
                   lambda r: r[0][2]["accounts"]["BALANCED"]["base"].update(net=.11),
                   lambda r: r[1][0].update(complete=99),
                   lambda r: r[0][0]["accounts"]["BALANCED"]["base"].update(drawdown=-.12)):
        changed = deepcopy(items)
        update(changed)
        assert not income_evidence.summary("past", *changed)["passed"]


def test_uninitialized_or_replaced_report_is_not_treated_as_historical_evidence(tmp_path):
    assert income_archive.read(tmp_path) is None
    file = income_archive.folder(tmp_path) / "report.json"
    file.parent.mkdir(parents=True)
    file.symlink_to(tmp_path / "missing.json")
    with pytest.raises(ValueError, match="档案"):
        income_archive.read(tmp_path)
