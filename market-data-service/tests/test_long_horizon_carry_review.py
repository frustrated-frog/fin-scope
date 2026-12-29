from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import carry_review as audit, protocol, quality_accounts, replay
from test_long_horizon_verify import quotes


def test_frozen_days_are_reconciled_against_held_shares_without_changing_orders():
    tape = quotes()
    first = tape.days.index(protocol.FIRST_SIGNAL)
    traded = next(event for event in replay.replay(tape)["L1"][0].account.events if event.get("filled"))
    index = tape.codes.index(traded["code"])
    tape.bars["volume"][first+2:first+24, index] = 0
    book = quality_accounts.record(replay.replay(tape)["L1"][0])
    original = deepcopy(book)
    short = replace(tape, days=tape.days[first:], bars=tape.bars[first:])
    result = audit.review(book, short, {})
    assert book == original
    assert result["staleDays"] == 22 and result["longGaps"] == 3
    assert 0 < result["peak"] < .1
    assert result["years"][0]["closing"] == book["curve"][-1]["equity"]
    book["curve"][20]["longGaps"] = 0
    with pytest.raises(ValueError, match="连续天数"):
        audit.review(book, short, {})


def test_stress_marks_only_missing_positions_and_resets_when_quoted():
    rows = [dict(day="2026-01-05", stale=1), dict(day="2026-01-06")]
    result = audit.risk(rows, [10000, 9500, 10500], [0, 2000, 0])
    assert result["drawdown"] == pytest.approx(-.05)
    assert result["haircutDrawdown"] == pytest.approx(-.09)
    assert result["zeroDrawdown"] == pytest.approx(-.25)
    assert result["peak"] == pytest.approx(2000 / 9500)
    assert result["peakDay"] == "2026-01-05"


def test_year_change_carries_cash_prior_marks_and_streaks_without_crossing_pnl(monkeypatch):
    days = ["2025-12-30", "2025-12-31", "2026-01-05", "2026-01-06"]
    rows = [dict(day=day, equity=balance, stale=1 if i < 2 else 0, fees=3., slippage=1., exposure=.5)
            for i, (day, balance) in enumerate(zip(days[1:], (251000, 250600, 250100), strict=True))]
    book = dict(capital=protocol.CAPITAL, curve=rows, contributions=[{"600001": x} for x in (1000., -400., -500.)])

    def verify(book, tape, first, *, paydays, on_mark):
        for row in book["curve"]:
            on_mark(row, row["equity"] * 100, {"600001": 200000} if row["stale"] else {})

    monkeypatch.setattr(audit.verify, "account", verify)
    first, second = audit.review(book, SimpleNamespace(days=days), {})["years"]
    assert first["opening"] == protocol.CAPITAL and second["opening"] == first["closing"] == 251000
    assert second["losses"] == [["600001", -900.]] and second["costs"] == 8
    assert second["drawdown"] == pytest.approx(250100 / 251000 - 1)
    assert second["zeroDrawdown"] == pytest.approx(248600 / 249000 - 1)
    book["contributions"][1]["600001"] += .01
    with pytest.raises(ValueError, match="不平"):
        audit.review(book, SimpleNamespace(days=days), {})


def test_rejects_wrong_capital_or_days_before_computing_unverified_summaries(tmp_path):
    for days, capital in [((), protocol.CAPITAL), (("2025-12-31",), 100000)]:
        with pytest.raises(ValueError, match="标准账户"):
            audit.review(dict(curve=[], capital=capital), SimpleNamespace(days=days), {})
    with pytest.raises(ValueError, match="版本不符"):
        audit.run(tmp_path, check_only=True)
