from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import continuous_market as audit, income_review, quality_accounts, quality_scores
from test_long_horizon_quality_accounts import sample


def test_data_handover_preserves_positions_orders_and_daily_account_wealth():
    tape, frames, columns, start, end = sample()
    split = sorted(frames)[1]
    expected = quality_accounts.launch(tape, frames, columns, start, end)
    groups = quality_accounts.accounts(quality_scores.RULES, income_review.RevisedAccount)
    quality_accounts.advance(groups, tape, frames, columns, start, split)
    left = replace(tape, days=tape.days[:split+1], bars=tape.bars[:split+1], sources=dict(restored=[]))
    first = audit.compact(left, start, groups)
    quotes = audit.closing(tape, split)
    day = tape.days[split]
    state = audit.transfer(groups, quotes, day)
    assert state == audit.state(groups, day)
    assert state["REPORT"]["base"]["holdings"] > 0
    assert len(first.codes) < len(tape.codes)
    quality_accounts.advance(groups, tape, frames, columns, split, end)
    last = audit.compact(tape, split, groups)
    refs = {k: tape.index[start:] for k in audit.REFERENCES}
    combined = audit.audit_tape(first, last, quotes, refs)
    assert combined.days == tape.days[start:]
    assert quality_accounts.results(groups, combined, 0, end-start) == expected
    with pytest.raises(ValueError, match="交接日"):
        audit.audit_tape(first, replace(last, days=last.days[1:]), quotes, refs)


def test_carry_refuses_missing_marks_unresolved_entitlements_and_unsettled_orders():
    tape, frames, columns, start, _ = sample()
    split = sorted(frames)[1]
    day = tape.days[split]
    groups = quality_accounts.accounts(("REPORT",), income_review.RevisedAccount)
    quality_accounts.advance(groups, tape, frames, columns, start, split)
    base = groups["REPORT"]["base"]
    with pytest.raises(ValueError, match="交接持股"):
        audit.transfer(groups, {}, day)
    quotes = audit.closing(tape, split)
    groups["REPORT"]["larger"].account.adjusted_marks["unsettled"] = 3.
    with pytest.raises(ValueError, match="交接持股"):
        audit.transfer(groups, quotes, day)
    assert isinstance(base.account, income_review.RevisedAccount)
    base.orders[split+1] = []
    with pytest.raises(ValueError, match="收盘不符"):
        audit.transfer(groups, quotes, day)


def test_first_order_must_have_the_same_capacity_on_either_source():
    event = dict(day="2022-01-04", kind="BUY", code="X", planned=100)
    books = dict(A=dict(base=dict(orders=[event])))
    left = {"X": (500, 10000)}
    right = {"X": (500, 10099)}
    assert audit.check_join(left, right, books, event["day"]) == dict(matched=1, differentVolume=1, checked=1)
    for wrong in ({}, {"X": (501, 10000)}):
        with pytest.raises(ValueError, match="成交证券或收盘"):
            audit.check_join(left, wrong, books, event["day"])
    with pytest.raises(ValueError, match="容量"):
        audit.check_join(left, {"X": (500, 9999)}, books, event["day"])


def test_etf_units_are_normalized_at_the_shared_close_and_missing_marks_fail():
    head = {k: np.array([10., 12., 11.]) for k in audit.REFERENCES}
    tail = {k: np.array([4., 6.]) for k in audit.REFERENCES}
    for values in audit.references(head, tail).values():
        assert values == pytest.approx([1., 1.2, 1.1, 1.65])
    tail["510880"][0] = np.nan
    with pytest.raises(ValueError, match="510880"):
        audit.references(head, tail)
