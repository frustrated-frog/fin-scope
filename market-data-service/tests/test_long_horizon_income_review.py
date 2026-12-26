from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, income_notices as notices, income_review, market, verify
from finscope_market_data.long_horizon.execution import Order


def make_tape(code, dates, last, resumed, actions):
    bars = np.zeros((len(dates), 1), dtype=early_prices.BAR)
    for k, price in [(0, last), (1, last), (-1, resumed)]:
        bars[k, 0]["previous"] = bars[k, 0]["opening"] = bars[k, 0]["close"] = price
        bars[k, 0]["volume"] = 100000
    bars[-1, 0]["ex"] = True
    return market.Tape(dates, (code,), bars, np.ones(len(dates)), np.ones(len(dates)), actions, {}, {})


def simulate(tape):
    code = tape.codes[0]
    account = income_review.RevisedAccount(10000)
    for i in range(1, len(tape.days)):
        orders = [Order(tape.days[0], code, 100, True)] if i == 1 else []
        account.step(tape, {code: 0}, i, orders)
    path = dict(curve=account.curve, orders=account.events, capital=10000, contributions=account.contributions,
                selections=[dict(day=tape.days[0], targets=[code])])
    verify.account(path, tape, 0)
    return path


def test_bonus_owned_during_halt_is_recorded_on_ex_day_and_preserves_original_archive():
    days = ("2015-11-20", "2015-11-23", "2016-02-24", "2016-02-25", "2016-06-20")
    tape = make_tape("000836", days, 23.09, 7.70, {})
    reviewed = notices.apply(tape)
    path = simulate(reviewed)
    assert not tape.actions and not tape.sources
    assert [e["kind"] for e in path["orders"]] == ["BUY", "HALT_BONUS", "RESUMED"]
    award = path["orders"][1]
    assert award["day"] == days[3] and award["bonus"] == 200 and award["reference"] == 7.70
    assert not award["credited"] and not path["curve"][-1]["receivable"]
    assert len({r["cash"] for r in path["curve"]}) == 1
    assert path["curve"][2]["stale"] == 1 and not reviewed.bars[3, 0]["volume"]
    changed = deepcopy(path)
    changed["orders"][1]["bonus"] -= 1
    with pytest.raises(ValueError, match="分配金额"):
        verify.account(changed, reviewed, 0)
    with pytest.raises(ValueError, match="重复"):
        notices.apply(reviewed)
    # Only the issuer dates are needed up to this point, not a future resumption or its reference price.
    prefix = notices.apply(replace(tape, days=days[:-1], bars=tape.bars[:-1]))
    assert simulate(prefix)["curve"] == path["curve"][:-1]
    other = notices.apply(make_tape("000836", days, 23.09, 7.72, {}))
    assert simulate(other)["curve"][-1]["unresolved"] == 1


@pytest.mark.parametrize(("code", "start", "last", "reference", "credit", "kinds"), [
    ("600547", ("2013-04-01", "2013-04-02"), 32.13, 31.97, 12.8, ["BUY", "MATCH"]),
    ("601088", ("2017-06-01", "2017-06-02"), 22.29, 19.32, 237.60, ["BUY", "HALT_CASH", "RESUMED"]),
])
def test_verified_special_distributions_replace_partial_payments_before_resumption(
        code, start, last, reference, credit, kinds):
    entry = next(n for n in notices.HALTED if n["code"] == code)
    term = {k: entry[k] for k in ("ex", "code", "record", "notice", "shares")}
    term.update(verified=True, cash=entry["original"])
    days = (*start, entry["record"], entry["ex"])
    if code == "601088":
        days += ("2017-09-01",)
    tape = make_tape(code, days, last, reference, {(entry["ex"], code): [term]})
    key, row = notices.during_halt(tape, entry)
    path = simulate(replace(tape, actions={key: row}))
    assert [e["kind"] for e in path["orders"]] == kinds
    assert path["curve"][-1]["receivable"] == credit
    assert path["curve"][-1]["cash"] == path["curve"][0]["cash"]
    assert term["cash"] == entry["original"]
    term["cash"] *= 2
    with pytest.raises(ValueError, match="原始归档"):
        notices.during_halt(tape, entry)


def test_lapsed_rights_do_not_grant_cash_or_bonus_and_only_match_the_registered_reference():
    dates = ("2015-04-07", "2015-04-08", "2015-04-16", "2015-04-17")
    tape = make_tape("002132", dates, 10.18, 8.72, {})
    path = simulate(tape)
    event = path["orders"][-1]
    assert event["kind"] == "RIGHTS_DECLINED" and not event["credited"] and not event["bonus"]
    assert path["curve"][-1]["equity"] == path["curve"][0]["equity"] - 146
    tape.bars[-1, 0]["previous"] = 8.73
    assert simulate(tape)["orders"][-1]["kind"] == "UNEXPLAINED"


def test_no_op_rounded_ex_day_still_earns_declared_cash():
    dates = ("2022-08-18", "2022-08-19", "2022-08-22", "2022-08-23")
    tape = make_tape("601989", dates, 3.86, 3.86, {})
    tape.bars[2] = tape.bars[1]
    reviewed = notices.apply(tape)
    assert simulate(reviewed)["curve"][-1]["receivable"] == .24
    assert not tape.actions


def test_only_unadjusted_consecutive_trades_without_actions_may_use_previous_and_both_limits_must_agree():
    dates = ("2014-11-12", "2014-11-13", "2014-11-14")
    tape = make_tape("601988", dates, 3.10, 3.09, {})
    row = dict(day=dates[-1], code="601988", last=310, before=310, after=309, up=340, down=278)
    restore = income_review.restore_previous
    assert not restore(tape, row, np.array([1, 1, 1.01]))
    assert not restore(replace(tape, actions={(dates[-1], "601988"): [{}]}), row, np.ones(3))
    assert not restore(tape, dict(row, after=308), np.ones(3))
    assert restore(tape, row, np.ones(3)) and not tape.bars[-1, 0]["ex"]
    assert tape.bars[-1, 0]["previous"] == 3.10
    event = dict(day=dates[-1], code="601988", kind="BUY", opening=3.32)
    books = {"test": {"base": dict(orders=[event])}}
    limits = {(dates[-1], "601988"): row}
    assert income_review.check_limits(books, limits) == 1
    event["opening"] = 3.40
    with pytest.raises(ValueError, match="价限判定"):
        income_review.check_limits(books, limits)
