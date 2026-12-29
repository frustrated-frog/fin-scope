from dataclasses import replace

import pytest

from finscope_market_data.long_horizon import continuous_study as study, quality_accounts, quality_scores
from test_long_horizon_quality_accounts import sample


def test_missing_or_modified_segmented_archive_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(study.budget_study, "identity", lambda _: {})
    with pytest.raises(ValueError, match="原仓位"):
        study.original(tmp_path, {})
    monkeypatch.setattr(study.store, "read_file", lambda *_: {"digest": "other"})
    with pytest.raises(ValueError, match="原仓位"):
        study.original(tmp_path, {})


def test_segment_uses_frozen_signals_and_reconciles_the_entire_first_prefix(tmp_path, monkeypatch):
    tape, samples, columns, start, end = sample()
    monkeypatch.setitem(study.spec.SPANS, "past", (tape.days[start], tape.days[end], "510880", 2))
    groups = quality_accounts.accounts(quality_scores.RULES)
    _, expected, _ = quality_accounts.launch(tape, samples, columns, start, end)
    parent = {"parts": {"past": {"launches": []}}}
    prior = dict(signals=[s.audit for s in samples.values()], trials=[dict(proof="key")])
    monkeypatch.setattr(study.path_study, "inputs", lambda name, tape, data, source: (tape, samples))
    monkeypatch.setattr(study.model, "adjust", lambda tape, samples, data: samples)
    monkeypatch.setattr(study.store, "unpack", lambda directory, proof: expected)
    with pytest.raises(ValueError, match="月末评分"):
        study.run_segment(tmp_path, groups, "past", parent, dict(prior, signals=[]), tape, (1, 2))
    _, proof = study.run_segment(tmp_path, groups, "past", parent, prior, tape, (1, 2))
    assert proof == "key"
    expected["REPORT"]["delay"]["curve"][0]["equity"] += .01
    with pytest.raises(ValueError, match="现金账户"):
        study.check_control(tmp_path, groups, "past", tape, samples, {}, prior)
    clipped = replace(tape, days=tape.days[start:], bars=tape.bars[start:], sources=dict(restored=[]))
    with pytest.raises(ValueError, match="连续交易缺少"):
        study.verify_all(groups, clipped)


def test_reference_restart_compounds_without_affecting_actual_ledger():
    prior = {k: dict(trials=[dict(accounts={r: {c: dict(net=n) for c in study.replay.CASES}
                                                  for r in study.model.RULES})])
             for k, n in zip(study.spec.SPANS, (.5, -.5, 0.), strict=True)}
    assert study.reset(prior)["OVERNIGHT"]["base"] == pytest.approx(-.25)
