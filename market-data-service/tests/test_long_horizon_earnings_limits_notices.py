from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import earnings_issues, earnings_limits_check as check
from finscope_market_data.long_horizon import earnings_limits_notices as notices, execution
from finscope_market_data.long_horizon import ledger, market, participation_notices, quality_accounts, replay, verify


def sample():
    cash, swap = notices.CASH, notices.SWAP
    days = ("2025-05-19", cash.record, cash.ex, notices.LAST, swap.record,
            notices.DELIST, swap.listing, "2026-10-30")
    bars = np.zeros((len(days), 3), dtype=market._BAR)
    bars["volume"] = 1_000_000
    for field in ("previous", "opening", "close"):
        bars[field] = [62.66, 13.06, 30.13]
        bars[field][2:, 0] = 61.33
    bars[2, 0]["ex"] = True
    bars[4, 1]["volume"] = 0
    bars[4, 1]["opening"] = 0
    bars[5:, 1] = np.zeros(1, dtype=market._BAR)
    bars[6:, 2]["close"] = 27.12
    bars[7, 2]["previous"] = 27.12
    bars[7, 2]["opening"] = 27.40
    row = dict(verified=True, notice=cash.notice, code=cash.code, ex=cash.ex, record=cash.record,
               cash=.9816900000000001, shares=0., period="2024-12-31")
    codes = (cash.code, swap.source, swap.target)
    return market.Tape(days, codes, bars, np.ones(8), np.ones(8), {(cash.ex, cash.code): [row]}, {}, {})


def launch(tape, size=1300):
    cash, old, new = tape.codes
    days = tape.days
    columns = {c: i for i, c in enumerate(tape.codes)}
    portfolio = replay.Portfolio("test")
    account = portfolio.account = participation_notices.CashReview(portfolio.capital)
    portfolio.selections = [dict(day=days[0], targets=list(tape.codes)), dict(day=days[-2], targets=[cash])]
    orders = [execution.Order(days[0], c, qty, True) for c, qty in ((cash, 100), (old, size), (new, 100))]
    account.step(tape, columns, 1, orders)
    cost = account.positions[old].cost + account.positions[new].cost
    for i in range(2, len(days)-1):
        account.step(tape, columns, i, ())
    if tape.exchanges:
        assert old not in account.positions and account.positions[new].cost == pytest.approx(cost)
    sells = execution.plan(days[-2], [], {}, {new: account.positions[new]}, account.equity, .05, .01)
    account.step(tape, columns, len(days)-1, sells)
    return quality_accounts.record(portfolio)


@pytest.mark.parametrize(("mode", "size", "assigned"), [
    ("whole", 1300, 568), ("extra", 1300, 569), ("whole", 2500, 1094), ("extra", 2500, 1094)
])
def test_recorded_shares_merge_with_an_existing_lot_without_cash_or_a_fill(mode, size, assigned):
    old = sample()
    tape = notices.apply(old, mode)
    assert not old.exchanges and old.actions[old.days[2], old.codes[0]][0]["cash"] < 1
    book = launch(tape, size)
    checks = verify.account(book, tape, 0)
    assert checks["exchanges"] == 1 and checks["fills"] == 4
    assert book["curve"][1]["receivable"] == 106.54
    prior, listed, sold = book["curve"][-3:]
    assert prior["cash"] == listed["cash"] and listed["holdings"] == 2
    assert listed["equity"] - prior["equity"] == pytest.approx((assigned+100)*27.12-size*13.06-3013)
    assert book["contributions"][-2][tape.codes[1]] == pytest.approx(0)
    assert book["orders"][-1]["filled"] == assigned + 100 and sold["holdings"] == 1
    assert earnings_issues.holdings(book["orders"], tape.days[-2]) == {"603259": 100, "601995": assigned+100}
    assert earnings_issues.holdings(book["orders"], tape.days[-1]) == {"603259": 100}


def test_no_announcement_visible_before_the_effective_day_and_no_double_replacement():
    tape = sample()
    limited = notices.apply(replace(tape, days=tape.days[:2]), "whole")
    assert limited.actions == tape.actions and not limited.exchanges
    partial = notices.apply(replace(tape, days=tape.days[:-2]), "whole")
    assert not partial.exchanges
    with pytest.raises(ValueError):
        notices.apply(partial, "whole")
    assert verify.account(launch(tape), tape, 0)["exchanges"] == 0
    with pytest.raises(ValueError):
        notices.apply(notices.apply(tape, "whole"), "whole")


@pytest.mark.parametrize("error", ["cash", "record", "quote", "halt", "delist", "listing", "mode"])
def test_changed_terms_or_trading_while_frozen_stop_reconciliation(error):
    tape = sample()
    cash = tape.actions[tape.days[2], tape.codes[0]][0]
    if error == "cash":
        cash["cash"] += .35
    elif error == "record":
        cash["record"] = "2025-05-19"
    elif error == "quote":
        tape.bars[2, 0]["previous"] += .01
    elif error == "halt":
        tape.bars[4, 1]["volume"] = 50
    elif error == "delist":
        tape.bars[5, 1]["close"] = 10
    elif error == "listing":
        tape.bars[6, 2]["volume"] = 0
    with pytest.raises(ValueError):
        notices.apply(tape, "unknown" if error == "mode" else "whole")


@pytest.mark.parametrize("error", ["issued", "surrendered", "carried", "target", "omitted", "repeated"])
def test_independent_rebuild_rejects_bad_delivery(error):
    tape = notices.apply(sample(), "whole")
    book = launch(tape)
    swap = book["orders"][-2]
    assert swap["kind"] == "EXCHANGE"
    if error == "omitted":
        book["orders"].remove(swap)
    elif error == "repeated":
        book["orders"].append(swap)
    elif error == "target":
        swap["target"] = tape.codes[0]
    else:
        swap[error] += 1
    with pytest.raises(ValueError, match="换股"):
        verify.account(book, tape, 0)


def test_unsupported_exchange_and_unregistered_lots_are_rejected():
    with pytest.raises(ValueError):
        replace(notices.SWAP, denominator=0)
    with pytest.raises(ValueError):
        replace(notices.SWAP, notice="2026-10-30")
    account = participation_notices.CashReview(10000)
    pos = account.positions[notices.SWAP.source] = ledger.Position(mark=13.06, missing=1)
    pos.add(notices.DELIST, 200, 2450.)
    with pytest.raises(ValueError, match="登记日"):
        account._exchange(notices.SWAP, {}, {})


def test_audit_separates_missing_cash_and_stock_from_a_write_down_after_the_endpoint():
    tape = sample()
    old = launch(tape)
    new = launch(notices.apply(tape, "whole"))
    counts, detail = check.compare(old, new, "whole")
    assert counts == {"changed": 1, "conflicts": 1, "deliveries": 1, "losses": 0}
    assert detail["creditCents"] == 10654 and detail["issued"] == 568
    assert detail["sales"][0]["quantity"] == 668
    with pytest.raises(ValueError, match="换入股数"):
        check.compare(old, new, "extra")
    new["curve"][0]["cash"] += 1
    with pytest.raises(ValueError, match="生效前"):
        check.compare(old, new, "whole")


def test_unchanged_controls_are_checked_beyond_summary_metrics():
    book = dict(curve=[dict(day="2025-05-20", cash=100)], orders=[])
    assert check.compare(book, book, "whole") == ({"unchanged": 1}, {})
    with pytest.raises(ValueError, match="发生变化"):
        check.compare(book, dict(book, orders=[dict(kind="BUY")]), "whole")


def test_unrelated_write_down_and_incorrect_cash_are_not_silently_explained():
    tape = sample()
    old, new = launch(tape), launch(notices.apply(tape, "whole"))
    next(e for e in new["orders"] if e["kind"] == "MATCH")["credited"] += .01
    with pytest.raises(ValueError, match="应收"):
        check.compare(old, new, "whole")
    old["orders"].append(dict(day="2026-10-29", kind="WRITE_DOWN", code="601995", loss=3013))
    with pytest.raises(ValueError, match="减记"):
        check.exposure(old)
