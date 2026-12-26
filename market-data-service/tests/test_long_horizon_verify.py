from copy import deepcopy
from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from finscope_market_data.long_horizon import analysis, market, protocol, replay, results, verify
from test_long_horizon_replay import fixture_tape


def quotes():
    tape = fixture_tape()
    prices = np.round(tape.bars["close"], 2)
    tape.bars["close"] = prices
    tape.bars["previous"][1:] = prices[:-1]
    tape.bars["opening"] = tape.bars["previous"]
    return replace(tape, sources={"packages": {}, "valuations": {}, "distributions": {}})


def publish(tmp_path, tape):
    runs = replay.replay(tape)
    study = analysis.analyze(tape, runs)
    last = date.fromisoformat(tape.days[-1])
    results.save(tmp_path, last, study, tape.sources, runs)
    return results.read(tmp_path, last, with_evidence=True)


def test_reconcile_saved_data_and_shorter_archive_without_calling_execution(tmp_path, monkeypatch):
    tape = quotes()
    last = date.fromisoformat(tape.days[-1])
    short = replace(tape, days=tape.days[:-9], bars=tape.bars[:-9], passive=tape.passive[:-9], index=tape.index[:-9])
    earlier = date.fromisoformat(short.days[-1])
    old = publish(tmp_path, short)
    report = publish(tmp_path, tape)
    monkeypatch.setattr(market, "load", lambda *_: tape)
    summary = verify.verify(tmp_path, last, prefixes=[earlier])
    assert summary["paths"] == summary["prefixPaths"] == 104
    assert summary["accounts"] == 8 and summary["orders"] >= summary["fills"] > 0
    assert summary["accountDays"] == 8 * (len(report["study"]["dates"]) - 1)
    old["evidence"]["portfolios"]["L1"][-1]["curve"][-1]["cash"] += .01
    with pytest.raises(ValueError, match="历史发生变化"):
        verify.prefix(old, report)
    tape.sources["valuations"]["2021-12-31"] = "changed"
    with pytest.raises(ValueError, match="原始行情"):
        verify.verify(tmp_path, last)


def test_reject_broken_trade_chronology_charges_and_offsetting_pnl():
    tape = quotes()
    first = tape.days.index(protocol.FIRST_SIGNAL)
    portfolio = replay.replay(tape)["L1"][0]
    book = portfolio.account
    path = dict(capital=portfolio.capital, orders=book.events, contributions=book.contributions,
                selections=portfolio.selections, curve=book.curve)
    verify.account(path, tape, first)
    for field, value, message in (("signal", book.events[0]["day"], "信号"), ("fee", 0., "费用"),
                                  ("kind", "SELL", "T\\+1"), ("opening", 1., "开盘价")):
        changed = deepcopy(path)
        changed["orders"][0][field] = value
        with pytest.raises(ValueError, match=message):
            verify.account(changed, tape, first)
    pnl = path["contributions"][0]
    a, b, *_ = pnl
    pnl[a] += 10.
    pnl[b] -= 10.
    with pytest.raises(ValueError, match="逐股归因"):
        verify.account(path, tape, first)
