from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import factor_replay as runner, income_audit, path_report, path_study


def test_wrong_sources_or_changed_scores_rejected_before_first_new_order(monkeypatch):
    tape = SimpleNamespace(sources={}, days=["2026-12-25"])
    source = dict(sourceDigest="changed", signals=[])
    with pytest.raises(ValueError, match="行情"):
        path_study.inputs("latest", tape, (None, None), source)
    source["sourceDigest"] = path_study.sealed.digest({})
    monkeypatch.setattr(runner, "frames", lambda *_: {})
    with pytest.raises(ValueError, match="评分"):
        path_study.inputs("latest", tape, (None, None), source)


def test_verification_requires_all_spans_and_full_count(tmp_path):
    with pytest.raises(ValueError, match="缺少区间"):
        path_study.validate(tmp_path, {}, {})
    parts = {name: dict(checks=dict(accounts=0), signals=[]) for name in path_study.spec.SPANS}
    parts["past"]["checks"]["accounts"] = 5440
    with pytest.raises(ValueError, match="评分"):
        path_study.validate(tmp_path, {}, parts)


def test_rollover_uses_original_fee_schedule_and_only_registered_eras():
    assert runner.era("past") == runner.era("middle") == "middle"
    assert runner.era("latest") == "latest"
    with pytest.raises(ValueError, match="登记"):
        runner.era("future")


def test_both_launch_modes_must_win_strictly_more_than_half_the_windows():
    stats = dict(cash=dict(count=48, winBase=24), carry=dict(count=48, winBase=25))
    part = dict(annual=dict(STEADY_PATH=stats))
    assert not path_report.rolling(part)["rolling"]
    stats["cash"]["winBase"] += 1
    assert path_report.rolling(part)["rolling"]
    stats["carry"]["winBase"] -= 1
    assert not path_report.rolling(part)["rolling"]


def test_all_registered_contrasts_use_the_correct_era_fund():
    pairs = {k: path_report.pairs(k) for k in path_study.spec.SPANS}
    assert sum(map(len, pairs.values())) == path_report.FAMILY == 27
    for name, rows in pairs.items():
        assert rows[0] == ("STEADY_PATH", "BALANCED")
        assert rows[-1][1] == ("510880" if name == "past" else "512890")
        assert len(set(rows)) == 9


def test_verifier_binds_all_trials_controls_and_every_prefix(tmp_path, monkeypatch):
    old = dict(proof="seal", days=242, accounts=dict(BALANCED={"base": {}}))
    source = dict(launches=[old], signals=[dict(day="2013-01-31")])
    part = dict(checks=dict(controls=5, accounts=40, priceChecks=12, fills=12),
                trials=[dict(source="seal", days=242, accounts=old["accounts"])], signals=source["signals"],
                prefixes=[dict(through=d, paths=40) for d in income_audit.CUTOFFS["past"]])
    calls = []
    monkeypatch.setattr(runner.quality_archive, "check_books", lambda *args: calls.append(args))
    args = (tmp_path, "past", source, part, path_study.model.RULES)
    runner.validate(*args)
    assert len(calls) == 1
    part["trials"][0]["source"] = "another"
    with pytest.raises(ValueError, match="对照"):
        runner.validate(*args)
    part["prefixes"].pop()
    with pytest.raises(ValueError, match="截断日期"):
        runner.validate(*args)
    assert len(calls) == 1


def test_early_prefix_rejects_future_dependent_decisions(monkeypatch):
    day = "2013-12-31"
    book = dict(capital=100., curve=[dict(day=day)], selections=[], orders=[], contributions=[{}])
    books = {"BALANCED": {"base": book}}
    monkeypatch.setattr(runner.earnings_study, "launch", lambda *args, **kwargs: ({}, books, {}))
    args = ("past", None, {}, ("BALANCED",), day, books)
    assert runner.prefix(*args, [])["paths"] == 1
    with pytest.raises(ValueError, match="未来"):
        runner.prefix(*args, [dict(day="2013-01-31")])
