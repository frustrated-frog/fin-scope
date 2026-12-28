from math import fsum

import pytest

from finscope_market_data.long_horizon.participation_attribution import Attribution, EFFECTS, flows

DATES = ["2025-01-31", "2025-02-03", "2025-02-04", "2025-02-05"]


def example():
    # The dividend is an asset, but cannot fund trades. Holding ends flat after the sale.
    return dict(capital=1000, orders=[
        dict(kind="BUY", day=DATES[1], code="A", filled=100, opening=9., gross=901., fee=5.),
        dict(kind="MATCH", day=DATES[2], code="A", credited=10.),
        dict(kind="SELL", day=DATES[3], code="A", filled=100, opening=11., gross=1099., fee=6.),
    ], curve=[
        dict(day=DATES[1], cash=94., receivable=0., equity=1094., fees=5., slippage=1., fills=1),
        dict(day=DATES[2], cash=94., receivable=10., equity=1104.),
        dict(day=DATES[3], cash=1187., receivable=10., equity=1197., fees=6., slippage=1., fills=1),
    ], contributions=[{"A": 94.}, {"A": 10.}, {"A": 93.}])


def build(book, dates=DATES):
    return Attribution.build(book, dates, [100., 105., 99., 120.], [10., 10., 10., 11.],
                             [1., 1.1, 1., 1.2])


def test_exact_geometric_linking_from_the_prior_close_separates_receivables_from_cash():
    path = build(example())
    assert path.equity == [100000, 109400, 110400, 119700]
    linked = path.window(0, 3, details=True)
    effects = linked["effects"]
    assert tuple(effects) == EFFECTS
    assert effects["tracking"] == pytest.approx(-.1)
    assert effects["style"] == pytest.approx(.1)
    assert effects["fees"] == pytest.approx((-5 * 1.2 / 1.1 - 6) / 1000)
    assert effects["slippage"] == pytest.approx((-1.2 / 1.1 - 1) / 1000)
    assert effects["receivable"] == pytest.approx(-.002)
    assert effects["cash"] == pytest.approx((-100 * 1.2 / 1.1 + 94 * (1 - 1/1.1) * 1.2 - 94 * .2) / 1000)
    assert fsum(effects.values()) == pytest.approx(.197 - .20)
    assert linked["positive"] == [dict(code="A", value=pytest.approx(effects["holdings"]))]
    local = path.window(1, 3)
    assert local["net"] == pytest.approx(1197 / 1094 - 1)
    assert fsum(local["effects"].values()) == pytest.approx(1197 / 1094 - 120 / 105)
    assert path.window(2, 3, details=True)["negative"][0]["value"] == pytest.approx(-100 / 1104)


def test_cannot_backfill_gaps_or_hide_a_credit_fee_or_trade_mismatch():
    for mutate in (lambda book: book["curve"][0].update(fees=4.),
                   lambda book: book["curve"][1].update(day=DATES[3]),
                   lambda book: book["curve"][2].update(cash=1188., receivable=9.),
                   lambda book: book["contributions"][0].update(A=93.99),
                   lambda book: book["orders"][0].update(gross=899.),
                   lambda book: book["orders"].append(dict(day="2099-01-02", kind="MATCH"))):
        book = example()
        mutate(book)
        with pytest.raises(ValueError):
            build(book)
    with pytest.raises(ValueError, match="基准"):
        build(example(), DATES[::-1])
    for a, b in ((-1, 2), (1, 1), (0, 4)):
        with pytest.raises(ValueError, match="窗口"):
            build(example()).window(a, b)


def test_rejected_order_costs_nothing_and_a_halted_bonus_needs_no_synthetic_cash():
    events = [dict(kind="BUY", code="A", gross=0., fee=0., filled=0, opening=10.),
              dict(kind="HALT_BONUS", code="A", credited=0., bonus=100)]
    assert flows(events)[2:] == (0, 0, 0, 0)
    events[0]["fee"] = 1.
    with pytest.raises(ValueError, match="空单"):
        flows(events)
