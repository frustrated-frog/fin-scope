from copy import deepcopy
from dataclasses import replace
import gzip

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, income_audit, market
from finscope_market_data.long_horizon import participation as study, participation_archive as store
from finscope_market_data.long_horizon import participation_audit, participation_study, quality_archive
from finscope_market_data.long_horizon import quality_scores, replay, signals


def test_beta_estimate_includes_intercept_and_requires_identical_consecutive_sessions():
    market_returns = np.linspace(-.02, .02, 60)
    levels = np.r_[1., np.cumprod(1 + market_returns)]
    returns = market_returns[:, None] * np.array([1., 2., -.5]) + np.array([.03, 0., .002])
    assert study.betas(returns, levels) == pytest.approx([1., 2., -.5])
    for bad in (levels[:-1], np.ones(61), np.r_[np.nan, levels[1:]], np.r_[0., levels[1:]]):
        with pytest.raises(ValueError, match="市场"):
            study.betas(returns, bad)
    returns[0, 0] = np.nan
    with pytest.raises(ValueError, match="完整"):
        study.betas(returns, levels)


def test_two_by_two_arms_and_fixed_controls_never_select_an_unregistered_rule():
    full = signals.WEIGHT
    strong = [(True, full), (False, full), (True, full), (False, full), (True, full), (False, .75 * full)]
    weak = [(False, .5 * full), (False, full), (False, full), (False, .5 * full), (True, full), (False, .75 * full)]
    assert [study.settings(k, True) for k in study.RULES] == strong
    assert [study.settings(k, False) for k in study.RULES] == weak
    with pytest.raises(ValueError, match="未登记"):
        study.settings("WINNER", True)


def section(day="2024-01-31", *, rising=True):
    x = np.linspace(-.01, .02, 60) * (1 if rising else -1)
    prices = np.r_[1., np.cumprod(1 + x)]
    frame = signals.Sample(np.array(["600000", "000001"]), np.array([10., 10.]), x[:, None] * [1, .1],
                           np.ones((21, 2)), np.ones(2))
    scores = dict(BALANCED=np.array([1., 2.]) / 3, QUIET=np.array([0., 1.]))
    audit = dict(day=day, market60=float(prices[-1] - 1))
    data = quality_scores.Section(frame, {"600000": 10., "000001": 10.}, scores, frozenset(), audit)
    return data, prices


def test_ranking_changes_only_the_quiet_component_and_uses_a_nonnegative_boundary():
    data, levels = section()
    sample = study.signal(data, levels)
    assert sample.responsive == pytest.approx([2/3, 1/3])
    assert sample.plan("ADAPT", {})[0] == ["600000", "000001"]
    assert sample.plan("BALANCED", {})[0] == ["000001", "600000"]
    assert replace(sample, audit=dict(market60=0.)).plan("ADAPT", {}) == sample.plan("UP_BETA", {})
    with pytest.raises(ValueError, match="错位"):
        study.signal(data, levels[::-1])


def small_run():
    dates = ("2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02")
    data, levels = section(rising=False)
    bars = np.zeros((len(dates), 2), dtype=early_prices.BAR)
    bars["opening"] = bars["previous"] = bars["close"] = 10.
    bars["volume"] = 10_000_000
    tape = market.Tape(dates, tuple(data.prices), bars, np.ones(4), np.ones(4), {}, {}, {})
    samples = {1: study.signal(data, levels)}
    return tape, samples


def test_round_lots_next_open_and_budget_apply_to_each_independent_cash_account(tmp_path):
    tape, samples = small_run()
    metrics, books, checks = study.launch("latest", tape, samples, 1, 3)
    assert checks["accounts"] == 30 and checks["accountDays"] == 60
    assert checks["priceChecks"] == checks["fills"] == 60
    assert books["ADAPT"] == books["CUT"]
    assert books["UP_BETA"] == books["BALANCED"]
    assert books["ADAPT"]["base"]["orders"][0]["planned"] == 500
    assert books["BALANCED"]["base"]["orders"][0]["planned"] == 1100
    assert books["STATIC"]["base"]["orders"][0]["planned"] == 800
    for group in books.values():
        for key, book in group.items():
            capital, _, lag = replay.CASES[key]
            assert book["capital"] == capital and book["selections"] == group["base"]["selections"]
            assert book["orders"][0]["day"] == tape.days[1 + lag]
    proof = quality_archive.save_in(tmp_path, books, check_only=False)
    row = dict(proof=proof, signal=tape.days[1], accounts=metrics)
    participation_study.check_control(tmp_path, row, books, metrics)
    books["BALANCED"]["delay"]["orders"][0]["filled"] += 100
    with pytest.raises(ValueError, match="逐笔"):
        participation_study.check_control(tmp_path, row, books, metrics)
    with pytest.raises(ValueError, match="待执行"):
        study.launch("latest", tape, samples, 1, 2)
    with pytest.raises(ValueError, match="月末信号"):
        study.launch("latest", tape, {}, 1, 3)


def test_checks_detect_wrong_snapshot_or_a_corrupt_order_file(tmp_path):
    tape, samples = small_run()
    accounts, books, checks = study.launch("latest", tape, samples, 1, 3)
    checks["controls"] = len(replay.CASES)
    directory = store.folder(tmp_path)
    proof = quality_archive.save_in(directory, books, check_only=False)
    source = dict(launches=[dict(days=2, proof="old", accounts=accounts)], sourceDigest="same",
                  signals=[samples[1].section.audit])
    item = dict(trials=[dict(source="old", proof=proof, accounts=accounts)], sourceDigest="same",
                checks=checks, signals=[samples[1].audit])
    store.check_part(tmp_path, source, item)
    for mutate in (lambda x: x["checks"].update(controls=4),
                   lambda x: x["signals"][0].update(market60=1.),
                   lambda x: x["trials"][0]["accounts"]["STATIC"].pop("delay"),
                   lambda x: x["trials"][0].update(source="changed"),
                   lambda x: x["trials"][0]["accounts"]["CUT"]["delay"].update(exposure=1.5),
                   lambda x: x["trials"][0]["accounts"]["BETA"]["base"].update(pending=-1),
                   lambda x: x["trials"][0]["accounts"]["ADAPT"]["base"].update(net=float("nan"))):
        bad = deepcopy(item)
        mutate(bad)
        with pytest.raises(ValueError):
            store.check_part(tmp_path, source, bad)
    (directory / (proof + ".json.gz")).write_bytes(gzip.compress(b"{}"))
    with pytest.raises(ValueError, match="账本"):
        store.check_part(tmp_path, source, item)


def test_cutoffs_require_same_times_and_paths_and_cannot_be_replaced(tmp_path):
    assert store.read(tmp_path, {"digest": "unused"}) is None
    path = tmp_path / "cutoffs.json"
    study_data = dict(result={name: dict(signals=[dict(day="2013-01-31")]) for name in income_audit.CUTOFFS})
    rows = {name: [dict(through=d, signals=1, paths=30, digest="a" * 64) for d in dates]
            for name, dates in income_audit.CUTOFFS.items()}
    participation_audit.validate(rows, study_data)
    store.finish(path, {}, rows, False)
    assert store.finish(path, {}, rows, True)["result"] == rows
    rows["latest"][0]["paths"] = 29
    with pytest.raises(ValueError, match="截点"):
        participation_audit.validate(rows, study_data)
    with pytest.raises(ValueError, match="不一致"):
        store.finish(path, {}, rows, True)
    alias = tmp_path / "alias.json"
    alias.symlink_to(path)
    with pytest.raises(ValueError, match="附件"):
        store.read_file(alias, {})


def test_deleting_a_future_signal_does_not_authorize_a_change_in_earlier_orders(tmp_path, monkeypatch):
    tape, samples = small_run()
    _, full, _ = study.launch("latest", tape, samples, 1, 3)
    monkeypatch.setattr(participation_audit.income_notices, "apply", lambda data: data)
    monkeypatch.setattr(participation_audit.income_scores, "history", lambda data, prior: None)
    monkeypatch.setattr(study, "frames", lambda data, history, name: samples)
    monkeypatch.setitem(participation_audit.spec.SPANS, "latest", (tape.days[1], tape.days[3], "512890", 1))
    expected = [samples[1].audit, dict(day=tape.days[3])]
    args = (tmp_path, "latest", tape, None, tape.days[3], full)
    matched = participation_audit.prefix(*args, expected)
    assert matched["signals"] == 1 and matched["paths"] == 30
    with pytest.raises(ValueError, match="基础信号"):
        participation_audit.prefix(*args, [dict(samples[1].audit, market60=2.)])
    full["ADAPT"]["delay"]["orders"][0]["planned"] += 100
    with pytest.raises(ValueError, match="委托"):
        participation_audit.prefix(*args, expected)
