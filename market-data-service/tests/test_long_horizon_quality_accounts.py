from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import protocol, quality_accounts, quality_scores, replay, starts, verify
from test_long_horizon_verify import quotes


def sample():
    tape = quotes()
    start = tape.days.index(protocol.FIRST_SIGNAL)
    frames = {}
    for i, (frame, prices, scores) in starts.frames(tape).items():
        weights = dict.fromkeys(quality_scores.RULES, scores["EP_ONLY"])
        frames[i] = quality_scores.Section(frame, prices, weights, frozenset(), {"day": tape.days[i]})
    columns = {code: i for i, code in enumerate(tape.codes)}
    return tape, frames, columns, start, len(tape.days) - 1


def test_neutral_scores_reproduce_all_archived_scenarios_and_verify_every_stress_book():
    tape, frames, columns, start, end = sample()
    expected, _ = starts.launch(tape, starts.frames(tape), columns, start, end)
    accounts, evidence, counts = quality_accounts.launch(tape, frames, columns, start, end)
    assert counts["accounts"] == len(quality_scores.RULES) * len(replay.CASES) == 25
    assert counts["accountDays"] == 25 * (end - start)
    assert counts["fills"] >= 25
    for key, cases in accounts.items():
        for case, metrics in cases.items():
            for name, value in expected["EP_ONLY"][case].items():
                assert metrics[name] == value
            assert evidence[key][case]["selections"] == evidence[key]["base"]["selections"]
            assert evidence[key][case]["orders"]
    first = evidence["REPORT"]
    assert first["delay"]["orders"][0]["day"] == tape.days[start + 2]
    assert not first["delay"]["curve"][0]["holdings"]
    assert first["friction"]["orders"][0]["fee"] > first["base"]["orders"][0]["fee"]
    with pytest.raises(ValueError, match="滑点"):
        verify.account(first["friction"], tape, start)
    with pytest.raises(ValueError, match="信号"):
        verify.account(first["delay"], tape, start)
    with pytest.raises(ValueError, match="本金"):
        quality_accounts.reconcile(first["smaller"], "base", tape, start, end)
    with pytest.raises(ValueError, match="未知"):
        verify.account(first["base"], tape, start, delay=0)
    for field, value, message in [("day", "2001-01-01", "日期"), ("fee", 999., "费用")]:
        changed = deepcopy(first["friction"])
        if field == "day":
            changed["curve"][0][field] = value
        else:
            changed["orders"][0][field] = value
        with pytest.raises(ValueError, match=message):
            quality_accounts.reconcile(changed, "friction", tape, start, end)
    first["base"]["selections"].append(first["base"]["selections"][0])
    with pytest.raises(ValueError, match="重复"):
        verify.account(first["base"], tape, start)


def test_empty_restart_and_calendar_gaps_cannot_silently_reuse_positions():
    tape, frames, columns, start, end = sample()
    second = sorted(frames)[1]
    _, evidence, _ = quality_accounts.launch(tape, frames, columns, second, end)
    account = evidence["REPORT"]["base"]
    assert account["orders"][0]["kind"] == "BUY"
    assert account["selections"][0]["day"] == tape.days[second]
    assert account["curve"][0]["day"] == tape.days[second + 1]
    del frames[second]
    with pytest.raises(ValueError, match="起始信号"):
        quality_accounts.launch(tape, frames, columns, second, end)
    with pytest.raises(ValueError, match="对应月末"):
        quality_accounts.launch(tape, frames, columns, start, end)


def test_two_chained_spans_reproduce_uninterrupted_batched_books_without_reset():
    tape, frames, columns, start, end = sample()
    split = sorted(frames)[1]
    expected = quality_accounts.launch(tape, frames, columns, start, end)
    groups = quality_accounts.accounts(quality_scores.RULES)
    quality_accounts.advance(groups, tape, frames, columns, start, split)
    with pytest.raises(ValueError, match="收盘日期"):
        quality_accounts.advance(groups, tape, frames, columns, start, end)
    base = groups["REPORT"]["base"]
    base.orders[split + 1] = ()
    with pytest.raises(ValueError, match="未处理委托"):
        quality_accounts.advance(groups, tape, frames, columns, split, end)
    base.orders.clear()
    quality_accounts.advance(groups, tape, frames, columns, split, end)
    assert quality_accounts.results(groups, tape, start, end) == expected
