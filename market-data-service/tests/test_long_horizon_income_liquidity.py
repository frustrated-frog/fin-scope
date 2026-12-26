from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, income_liquidity as stress, income_review, market
from finscope_market_data.long_horizon.execution import Order


def sample(resumed):
    days = ["2016-07-{:02d}".format(i + 1) for i in range(23 if resumed else 22)]
    bars = np.zeros((len(days), 1), dtype=early_prices.BAR)
    for i in ([0, 1, 22] if resumed else [0, 1]):
        bars[i]["previous"] = bars[i]["opening"] = bars[i]["close"] = 12.
        bars[i]["volume"] = 100000
    code = "600000"
    tape = market.Tape(tuple(days), (code,), bars, np.ones(len(days)), np.ones(len(days)), {}, {}, {})
    account = income_review.RevisedAccount(10000)
    for i in range(1, len(days)):
        account.step(tape, {code: 0}, i, [Order(days[0], code, 100, True)] if i == 1 else [])
    book = dict(curve=account.curve, orders=account.events, contributions=account.contributions,
                capital=10000, selections=[dict(day=days[0], targets=[code])])
    return book, tape


def test_end_during_halt_changes_valuation_but_not_cash_and_resumption_does_not_rewrite_drawdown():
    book, tape = sample(False)
    before = deepcopy(book)
    stale = stress.value_book(book, tape, 0)
    assert book == before
    assert stale["duration"] == stale["staleDays"] == 20
    assert stale["longDays"] == 1 and stale["maxDay"] == "2016-07-03"
    assert stale["endValue"] == 1200 and stale["maxCount"] == stale["endCount"] == 1
    nav = stale["scenarios"]
    assert nav["discount"]["net"] == pytest.approx(nav["book"]["net"] - .024)
    assert nav["zero"]["net"] == pytest.approx(nav["book"]["net"] - .12)
    assert nav["zero"]["recovery"] is None
    after = stress.value_book(*sample(True), 0)
    assert after["endCount"] == 0 and after["staleDays"] == 20
    assert after["scenarios"]["book"]["net"] == after["scenarios"]["zero"]["net"]
    assert after["scenarios"]["zero"]["drawdown"] == nav["zero"]["drawdown"]
    book["curve"][-1]["longGaps"] = 0
    with pytest.raises(ValueError, match="无成交计数"):
        stress.value_book(book, tape, 0)


def test_first_drawdown_trough_last_peak_and_recovery_use_cash_opening():
    dates = list("abcdef")
    summary = stress.worst(dates, [10, 10, 8, 8, 10, 11])
    assert (summary["peak"], summary["trough"], summary["recovery"]) == ("b", "c", "e")
    assert summary["drawdown"] == pytest.approx(-.2)
    down = stress.worst(dates[:2], [10, 9])
    assert down["peak"] == "a" and not down["recovery"]


def test_stale_rollups_count_endings_without_repricing_a_reference_fund():
    rows = [dict(references={"510300": -.04, "510880": -.09}) for _ in range(3)]
    full, end = (stress.value_book(*sample(resumed), 0) for resumed in (True, False))
    summary = stress.summary([full, full, end], rows, "510880")
    rolling = summary["rolling"]
    assert rolling["count"] == rolling["stale"] == 2 and rolling["ending"] == 1
    assert rolling["book"]["wins"] == rolling["discount"]["wins"] == {"510300": 2, "510880": 2}
    assert rolling["zero"]["wins"] == {"510300": 1, "510880": 1}
    with pytest.raises(ValueError, match="账户缺失"):
        stress.summary([full], rows, "510880")
