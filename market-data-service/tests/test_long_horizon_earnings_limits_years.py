from collections import Counter
from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import earnings_limits as limits, earnings_limits_calendar as calendar
from finscope_market_data.long_horizon import earnings_limits_years as years, replay


def sample():
    days = ["2023-11-30", "2023-12-01", "2024-01-02", "2024-12-31"]
    data = dict(trials=[dict(accounts={})])
    board = dict(full={}, paths={case: {"carry": {}} for case in replay.CASES})
    books = {}
    for i, key in enumerate(limits.RULES):
        books[key] = {}
        board["full"][key] = {}
        data["trials"][0]["accounts"][key] = {}
        for case, (capital, _, _) in replay.CASES.items():
            first, last = i*1000, i*1000 - 100
            changes = [{"600000": first}, {"000001": -i*100}, {"000002": i*100+last}]
            curve = [dict(day=day, equity=capital+sum(sum(x.values()) for x in changes[:j]))
                     for j, day in enumerate(days[1:], 1)]
            book = books[key][case] = dict(capital=capital, contributions=changes, curve=curve)
            metric = years.risk.point(book, 0, len(curve))
            board["full"][key][case] = dict(metric, pending=0)
            data["trials"][0]["accounts"][key][case] = dict(metric, pending=0)
            board["paths"][case]["carry"][key] = dict(net=[last/(capital+first)])
    parent = dict(days=3, months=[dict(start=days[1], end=days[1]), dict(start=days[2], end=days[3])],
                  windows=[dict(start=days[2], end=days[3])])
    return days, books, data, board, parent


def test_account_money_is_additive_across_calendar_boundaries_while_returns_compound():
    days, books, data, board, parent = sample()
    result = years.collect(books, data, days)
    years.validate(result, parent, board)
    assert [r["days"] for r in result] == [1, 2]
    first, second = [r["cases"]["base"] for r in result]
    assert first["cents"]["D_BOTH"] == 700000
    assert second["cents"]["D_BOTH"] == 690000
    assert second["pairs"]["D_BOTH-BALANCED"]["losses"] == [["000001", -70000, 0]]
    assert len(second["pairs"]) == 7
    assert first["pairs"]["D_BOTH-B_BOTH"]["positive"] == 100000


def test_positive_and_negative_contributions_keep_the_missing_side_and_rank_by_difference():
    left = Counter({"600000": 300, "600001": 200, "600002": 500, "600003": 50})
    right = Counter({"600002": 900, "600004": 135, "600005": -289})
    pair = years.difference(left, right)
    years.check_pair(pair, sum(left.values())-sum(right.values()))
    assert pair["count"] == 6 and pair["positive"] == 839 and pair["negative"] == -535
    assert pair["gains"] == [["600000", 300, 0], ["600005", 0, -289], ["600001", 200, 0]]
    assert pair["losses"] == [["600002", 500, 900], ["600004", 0, 135]]


@pytest.mark.parametrize("error", ["year", "side", "amount", "order", "funds", "annual", "total"])
def test_bad_explanations_or_cash_restart_in_place_of_carry_are_rejected(error):
    days, books, data, board, parent = sample()
    rows = years.collect(books, data, days)
    group = rows[-1]["cases"]["base"]
    pair = group["pairs"]["D_BOTH-BALANCED"]
    if error == "year":
        rows[0]["start"] = days[2]
    elif error == "side":
        pair["losses"][0][1] *= -1
    elif error == "amount":
        pair["positive"] += 1
    elif error == "order":
        pair["gains"].append(deepcopy(pair["gains"][0]))
    elif error == "funds":
        group["cents"]["DUAL"] = .5
    elif error == "annual":
        board["paths"]["base"]["carry"]["D_BOTH"]["net"][0] = 6900/250000
    elif error == "total":
        board["full"]["D_BOTH"]["base"]["net"] += .001
    with pytest.raises(ValueError):
        years.validate(rows, parent, board)


def test_cent_reconciliation_rejects_offsetting_changes_on_different_days():
    days, books, data, _, _ = sample()
    path = books["D_BOTH"]["base"]["contributions"]
    path[0]["000002"] = .01
    path[2]["000002"] -= .01
    with pytest.raises(ValueError, match="逐股损益"):
        years.collect(books, data, days)


def test_separately_sealed_calendar_requires_the_same_parent(tmp_path):
    study = {"digest": "parent"}
    assert calendar.read(tmp_path, {}, study) is None
    file = limits.folder(tmp_path) / "calendar.json"
    calendar.store.finish(file, calendar.identity(study), {}, False)
    with pytest.raises(ValueError):
        calendar.read(tmp_path, {}, {"digest": "other"})
    with pytest.raises(ValueError, match="缺少区间"):
        calendar.read(tmp_path, {}, study)
