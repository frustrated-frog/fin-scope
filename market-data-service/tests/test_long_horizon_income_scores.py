from collections import Counter
from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import income_execution, income_market, income_scores, market, verify
from finscope_market_data.long_horizon.execution import Order, Print


def payment(day, cash, shares=0., verified=True):
    return dict(ex=day, notice=day[:4] + "-01-01", record=day[:4] + "-02-01", verified=verified, cash=cash, shares=shares)


def test_three_complete_distribution_years_adjust_old_and_contemporaneous_cash_without_future_changes():
    rows = [payment("2010-03-05", 1.), payment("2011-05-06", 1., 1.), payment("2012-07-01", 2.),
            payment("2013-05-09", 100., 1.), payment("2014-06-06", 400., 100.)]
    assert income_scores.payout(rows, "2013-01-31") == 1.
    assert income_scores.payout(rows, "2013-08-30") == .5
    assert income_scores.payout(rows[1:], "2013-08-30") == 0.
    rows[0]["verified"] = False
    assert income_scores.payout(rows, "2013-08-30") is None
    rows[0]["verified"] = True
    rows[0]["notice"] = "2013-01-01"
    assert income_scores.payout(rows, "2013-08-30") is None


def test_market_regression_matches_least_squares_and_skips_last_month_in_score():
    random = np.random.default_rng(7)
    x = random.normal(size=36) / 12
    stock = random.normal(size=(36, 3)) / 7 + x[:, None]
    adjusted, raw = income_scores.strength(stock, x)
    design = np.column_stack((np.ones(36), x))
    least_squares = np.linalg.lstsq(design, stock, rcond=None)[0]
    residuals = (stock - design @ least_squares)[24:35]
    np.testing.assert_allclose(adjusted, residuals.mean(axis=0) / residuals.std(axis=0, ddof=1))
    np.testing.assert_allclose(raw, stock[24:35].mean(axis=0) / stock[24:35].std(axis=0, ddof=1))
    np.testing.assert_allclose(adjusted, income_scores.strength(stock + .04 + x[:, None] * .9, x)[0])
    assert np.isnan(income_scores.strength(2 * x[:, None], x)[0][0])
    with pytest.raises(ValueError, match="36"):
        income_scores.strength(stock[1:], x[1:])


def test_monthly_returns_require_prior_close_and_exclude_empty_months_and_current_listing():
    bars = np.zeros((3, 3), dtype=market._BAR)
    bars["close"][[0, 2], 0] = [11., 10.5]
    bars["previous"][[0, 2], 0] = [10., 10.]
    bars["volume"][[0, 2], 0] = [5, 6]
    bars[:, 1] = bars[:, 0]
    bars["previous"][0, 1] = 0
    r = income_scores.monthly(bars)
    assert r[0] == pytest.approx(1.1 * 1.05 - 1)
    assert np.isnan(r[1:]).all()


def test_changing_identifier_midmonth_does_not_double_returns_or_invent_a_second_position():
    days = ("2025-02-14", "2025-02-17")
    bars = np.zeros((2, 2), dtype=market._BAR)
    bars["close"][0, 0] = 72.18
    bars["close"][1, 1] = 68.01
    tape = market.Tape(days, ("300114", "302132"), bars, np.ones(2), np.ones(2), {(days[0], "300114"): [{}]}, {}, {})
    fixed = income_market.normalize(tape)
    assert fixed.codes == ("302132",) and fixed.bars["close"][:, 0].tolist() == [72.18, 68.01]
    assert (days[0], "302132") in fixed.actions and bars["close"][0, 1] == 0
    bars["close"][0, 1] = 1.
    with pytest.raises(ValueError, match="报价冲突"):
        income_market.normalize(tape)
    other = replace(tape, bars=bars[:, :1], codes=("300114",))
    assert income_market.normalize(other).codes == ("302132",)


@pytest.mark.parametrize("code,cost,fee", [("600000", 5.30, 15.30), ("000001", 5.26, 15.26)])
def test_old_transfer_costs_change_affordability_and_reconcile_both_directions(code, cost, fee):
    order = Order("2015-04-30", code, 1000, True)
    day = "2015-05-04"
    assert income_execution.costs(order, day, 10., 1000, 1) == (10000., cost)
    assert income_execution.costs(replace(order, buy=False), day, 10., 1000, 1) == (10000., fee)
    assert income_execution.costs(order, "2015-08-03", 10., 1000, 1) == (10000., 5.2)
    quote = Print(10., 10., False, 1000000)
    assert income_execution.historical_fill(order, quote, day, 10010.2, 0, 1)[0] == 900
    bar = np.zeros(1, dtype=market._BAR)[0]
    bar["opening"] = bar["previous"] = 10.
    book = income_execution.HistoricalAccount(20000.)
    for i, d in enumerate([day, "2015-05-05"]):
        trade = replace(order, buy=not i)
        changes = Counter()
        book._execute(d, trade, bar, 1000000, Counter(), changes)
        delta = verify.transaction(book.events[-1], trade.signal, bar, 1000000, 1000)
        assert delta == verify.cents(changes[code])
    assert not book.positions
