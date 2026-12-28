from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import earnings_issues as issues, earnings_review as review
from finscope_market_data.long_horizon import participation_risk as risk


def buy(code="000728", day="2020-10-13"):
    return dict(day=day, code=code, kind="BUY", filled=100)


@pytest.mark.parametrize("code,ex,prior,price", [
    ("000750", "2020-01-14", 5.26, 4.81), ("000728", "2020-10-22", 10.52, 9.36),
    ("600008", "2020-09-29", 3.15, 2.95), ("002142", "2021-12-02", 38.88, 37.17),
    ("601108", "2022-04-12", 8.48, 8.09), ("600958", "2022-04-29", 9.22, 9.05),
])
def test_reference_check_requires_the_record_holding_and_never_adds_subscription_shares(code, ex, prior, price):
    event = dict(day=ex, code=code, kind="UNEXPLAINED", credited=0., bonus=0, prior=prior, reference=price)
    start = buy(code, issues.RIGHTS[code, ex][0])
    assert issues.rights([start, event]) == {code: 100}
    for patch in (dict(day="2022-05-01"), dict(credited=1), dict(bonus=1), dict(kind="WRITE_DOWN"),
                  dict(reference=price-.01)):
        with pytest.raises(ValueError):
            issues.rights([start, dict(event, **patch)])
    for invalid in ([event], [start, event, event], [start, buy(code, ex), event]):
        with pytest.raises(ValueError):
            issues.rights(invalid)


@pytest.mark.parametrize("quoted", [False, True])
def test_untraded_terminal_marks_are_checked_without_using_later_quotes_as_cash(quoted):
    days = ["2024-09-05", "2024-09-30", "2024-10-10"]
    bars = np.zeros((3, 1), dtype=[("close", float), ("volume", int)])
    bars["close"][:, 0] = [14.7, 14.7 if quoted else 0., 16.17]
    bars["volume"][:, 0] = [100, 0, 200]
    tape = SimpleNamespace(days=days, bars=bars)
    row = dict(day=days[1], equity=1500, cash=20, receivable=10, holdings=1, stale=1)
    book = dict(orders=[buy("601211", days[0])], curve=[row])
    metric = dict(pending=1, basisGaps=0)
    data = issues.review(book, metric, tape, {"601211": 0}, boundaries=[0, 1])
    assert data["marks"] == [dict(day=days[1], code="601211", shares=100, mark=14.7, last=days[0],
                                  lastClose=14.7, quoted=quoted, nextDay=days[2], nextClose=16.17)]
    bars["close"][2, 0] = 17.81
    assert issues.marks(book, row, tape, {"601211": 0})[0]["mark"] == 14.7
    assert row["equity"] == 1500
    with pytest.raises(ValueError, match="期末估值"):
        issues.marks(book, dict(row, equity=1600), tape, {"601211": 0})
    with pytest.raises(ValueError, match="未归类"):
        issues.review(book, dict(metric, pending=0), tape, {"601211": 0})


def test_record_and_terminal_balance_reconstructs_sales_and_bonus():
    orders = [buy(), dict(kind="MATCH", day="2020-10-14", code="000728", bonus=20),
              dict(kind="SELL", day="2020-10-15", code="000728", filled=40)]
    assert issues.holdings(orders, "2020-10-14") == {"000728": 120}
    assert issues.holdings(orders, "2020-10-16") == {"000728": 80}
    orders[-1]["filled"] = 200
    with pytest.raises(ValueError, match="负股数"):
        issues.holdings(orders, "2020-10-16")


def test_full_difference_reconciles_in_cents_for_gainers_losers_and_cash():
    a = dict(capital=100, curve=[dict(equity=112.04)], contributions=[{"X": 15, "Y": -2.96}])
    b = dict(capital=100, curve=[dict(equity=110)], contributions=[{"X": 8., "Y": 2.}])
    books = dict(A=dict(base=a), B=dict(base=b))
    result = review.differences(books, "A", "B")
    assert result == dict(left="A", right="B", count=2, cents=204,
                          gain=[dict(code="X", cents=700)], loss=[dict(code="Y", cents=-496)])
    a["contributions"][0]["Y"] -= .01
    with pytest.raises(ValueError, match="未能还原"):
        review.differences(books, "A", "B")


def test_incomplete_last_month_only_enters_full_replay_and_carry_flags_a_stale_open():
    dates = ["2026-10-30", "2026-11-02", "2026-11-30", "2026-12-01", "2026-12-25"]
    rows = [dict(day=d, equity=n, stale=int(n == 120)) for d, n in zip(dates[1:], [110, 120, 105, 108])]
    book = dict(curve=rows, capital=100)
    months = review.monthly({"A": {"base": book}}, dates, [0, 2])
    assert [r["complete"] for r in months] == [True, False]
    assert months[-1]["nets"]["A"] == pytest.approx(-.10)
    assert months[0]["nets"]["A"] == pytest.approx(.20)
    assert risk.point(book, 2, 4)["flagged"] == 1
    assert risk.point(book, 3, 4)["flagged"] == 0
    assert risk.point(book, 2, 4)["drawdown"] == pytest.approx(-.125)
