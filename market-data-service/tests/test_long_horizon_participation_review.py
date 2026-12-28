from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, ledger, market
from finscope_market_data.long_horizon import participation_notices as notices, participation_review as review


@pytest.mark.parametrize("symbol,date,prior,reference", [
    ("600118", "2013-08-14", 15.36, 13.07), ("600089", "2017-06-09", 9.66, 9.32),
    ("601108", "2022-04-12", 8.48, 8.09),
])
def test_rights_need_prior_ownership_zero_credit_and_the_exact_ex_date(symbol, date, prior, reference):
    record = notices.RIGHTS[symbol, date][0]
    book = dict(orders=[
        dict(day=record, code=symbol, kind="BUY", filled=500),
        dict(day=date, code=symbol, kind="UNEXPLAINED", prior=prior, reference=reference, credited=0., bonus=0),
    ])
    assert notices.examine(book) == ({symbol: 1}, 0)
    for update in (dict(credited=1.), dict(bonus=1), dict(reference=reference-.01), dict(day=record)):
        bad = deepcopy(book)
        bad["orders"][1].update(update)
        with pytest.raises(ValueError):
            notices.examine(bad)
    with pytest.raises(ValueError, match="未持有"):
        notices.examine(dict(orders=book["orders"][1:]))


def sample():
    days = (notices.RECORD, notices.EX, "2022-04-12", notices.RESUME)
    bars = np.zeros((len(days), 1), dtype=early_prices.BAR)
    bars["close"][:, 0] = [3.95, 0., 0., 3.51]
    bars["previous"][:, 0] = [4.01, 0., 0., 3.90]
    bars["volume"][:, 0] = [10000, 0, 0, 12000]
    terms = [dict(verified=True, notice="2022-04-01", cash=.05, shares=0., record=notices.RECORD, ex=notices.EX)]
    return market.Tape(days, (notices.HALT,), bars, np.ones(4), np.ones(4), {(notices.EX, notices.HALT): terms},
                       {}, {})


def replay(tape, account_class):
    account = account_class(5000.)
    account.positions[notices.HALT] = ledger.Position(quantity=1000, mark=3.95)
    account.cash -= 3950.
    account.events.append(dict(day=notices.RECORD, code=notices.HALT, kind="BUY", filled=1000))
    for i in range(1, len(tape.days)):
        account.step(tape, {notices.HALT: 0}, i, ())
    return dict(orders=account.events, curve=account.curve, selections=[])


def test_halted_dividend_is_removed_from_mark_and_only_credited_as_receivable():
    tape = sample()
    notices.validate_tape(tape)
    old, new = replay(tape, ledger.Account), replay(tape, notices.CashReview)
    assert notices.examine(old) == ({}, 1000)
    assert notices.examine(new) == ({}, 0)
    assert [r["equity"] for r in new["curve"]] == [4990., 4990., 4600.]
    assert all(r["cash"] == 1050. and r["receivable"] == 40. for r in new["curve"])
    assert review.compare(old, new, 1000) == dict(quantity=1000, credited=40., tradesChanged=False, targetsChanged=False)
    new["curve"][0]["cash"] += 40.
    with pytest.raises(ValueError, match="提前"):
        review.compare(old, new, 1000)
    old["orders"].pop()
    with pytest.raises(ValueError, match="复牌"):
        notices.examine(old)


def test_reject_inconsistent_tape_or_a_notice_after_the_record_date():
    tape = sample()
    tape.actions[notices.EX, notices.HALT][0]["notice"] = notices.EX
    with pytest.raises(ValueError, match="行情"):
        notices.validate_tape(tape)
    with pytest.raises(ValueError, match="除息"):
        replay(tape, notices.CashReview)
    fetched = sample()
    fetched.bars["volume"][2, 0] = 1
    with pytest.raises(ValueError, match="行情"):
        notices.validate_tape(fetched)
