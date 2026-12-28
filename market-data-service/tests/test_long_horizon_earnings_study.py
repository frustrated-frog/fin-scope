from copy import deepcopy
from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import earnings_archive as archive, earnings_inputs as inputs
from finscope_market_data.long_horizon import earnings_signals as model, earnings_study as study
from finscope_market_data.long_horizon import income_audit, participation_archive as store
from finscope_market_data.long_horizon import participation_study, quality_archive, replay


def inputs_at_close():
    stamps = [f"2022-{i:02d}-28" for i in range(1, 13)]
    old = dict(day=stamps[-1], complete=170, scoreDigest="a" * 64)
    row = dict(day=old["day"], count=170, original=old["scoreDigest"], digest="b" * 64, stale=False)
    for lag, label in enumerate(("current", "delayed")):
        grid, edition = inputs.required(stamps, old["day"], lag)
        row[label] = dict(dates=list(grid), vintage=edition.cutoff, matched=159, valued=160, peers=150,
                          common=145, flat=12)
    return row, old, stamps


def test_audit_prohibits_late_or_substituted_vintages_and_impossible_intersections():
    row, old, dates = inputs_at_close()
    archive.check_signal(row, old, dates)
    for patch in (dict(vintage=row["current"]["vintage"]), dict(dates=row["current"]["dates"]),
                  dict(common=151), dict(common=139), dict(flat=-1), dict(matched=149), dict(valued=160.5)):
        with pytest.raises(ValueError):
            archive.check_signal(dict(row, delayed=dict(row["delayed"], **patch)), old, dates)
    with pytest.raises(ValueError, match="过期"):
        archive.check_signal(dict(row, stale=True), old, dates)
    with pytest.raises(ValueError, match="原股票池"):
        archive.check_signal(row, dict(old, scoreDigest="later"), dates)
    with pytest.raises(ValueError, match="区间"):
        study.prepare(None, None, "past")


def test_archive_freezes_manifest_and_verification_never_replaces_an_existing_run(tmp_path):
    path = tmp_path / "report.json"
    current = dict(digest=store.PARENT)
    key = archive.identity(current, dict(sources=["x"]))
    data = {"samples": 10}
    first = store.finish(path, key, data, False)
    assert store.finish(path, key, data, True) == first
    with pytest.raises(ValueError):
        store.finish(path, archive.identity(current, dict(sources=["y"])), data, True)
    with pytest.raises(ValueError):
        store.finish(path, key, {"samples": 11}, False)
    with pytest.raises(ValueError):
        store.finish(path, key, {"samples": 11}, True)
    assert store.finish(path, key, data, True) == first


def test_control_requires_all_original_trades_even_if_nav_matches(tmp_path):
    books = {model.BASE: {case: dict(orders=[dict(price=1.2)]) for case in replay.CASES}}
    proof = quality_archive.save_in(tmp_path, books, check_only=False)
    metrics = {model.BASE: {case: dict(net=.1) for case in replay.CASES}}
    source = dict(signal="2019-03-29", proof=proof, accounts=metrics)
    participation_study.check_control(tmp_path, source, books, metrics)
    books[model.BASE]["delay"]["orders"][0]["price"] = 1.21
    with pytest.raises(ValueError, match="逐笔"):
        participation_study.check_control(tmp_path, source, books, metrics)


def test_era_requires_prefixes_counts_and_proofs_and_finite_exposures(tmp_path):
    signal, old, stamps = inputs_at_close()
    record = dict(net=.13, drawdown=-.1, fills=4, costRate=.001, pending=0, basisGaps=0, exposure=.95)
    accounts = {k: {c: record.copy() for c in replay.CASES} for k in model.RULES}
    proof = quality_archive.save_in(tmp_path, accounts, check_only=False)
    original = dict(days=44, proof="c" * 64, accounts={model.BASE: deepcopy(accounts[model.BASE])})
    source = dict(sourceDigest="market", launches=[original], signals=[old])
    trial = dict(days=44, proof=proof, source=original["proof"], accounts=accounts)
    paths = archive.PATHS
    checks = dict(accounts=paths, controls=5, fills=4*paths, priceChecks=4*paths, accountDays=44*paths)
    prefixes = [dict(through=d, paths=paths, signals=1, digest="d" * 64) for d in income_audit.CUTOFFS["latest"]]
    part = dict(signals=[signal], prefixes=prefixes, trials=[trial], checks=checks, sourceDigest="market")

    def verify(data):
        archive.check_part(tmp_path, "latest", source, data, stamps)

    verify(part)
    for change in (dict(checks=dict(checks, controls=4)), dict(sourceDigest="other"), dict(signals=[]),
                   dict(prefixes=prefixes[1:]), dict(trials=[dict(trial, source="other")]),
                   dict(trials=[dict(trial, days=45)]), dict(checks=dict(checks, priceChecks=0))):
        with pytest.raises(ValueError):
            verify(dict(part, **change))
    accounts["DUAL"]["larger"]["exposure"] = float("nan")
    with pytest.raises(ValueError, match="指标"):
        verify(part)
    accounts["DUAL"]["larger"]["exposure"] = .95
    (tmp_path / (proof + ".json.gz")).write_bytes(b"altered")
    with pytest.raises(ValueError, match="摘要"):
        verify(part)


def test_removing_future_data_must_match_signals_and_every_account_path(monkeypatch, tmp_path):
    day, at = "2019-12-31", "2019-03-29"
    row = dict(day=day, equity=100)
    book = dict(capital=100, orders=[], curve=[row], selections=[dict(day=at)], contributions=[{}])
    full = {"DUAL": {"base": dict(book, selections=[*book["selections"], dict(day=day)])}}
    source = dict(signals=[dict(day=at), dict(day=day)])
    data = inputs.Inputs([at, day], {at: {}, day: {}}, {at: {}, day: {}})
    monkeypatch.setattr(study.early_audit, "truncate", lambda raw, _, stamp: (stamp, {}))
    monkeypatch.setattr(study, "prepare", lambda root, short, name: short)
    monkeypatch.setattr(study.income_scores, "history", lambda tape, prior: prior)

    def frames(tape, history, name, subset, expected):
        assert tape == day and history == "prior" and expected == [dict(day=at)]
        assert list(subset.ratios) == list(subset.industries) == [at]
        return {0: SimpleNamespace(audit=dict(day=at))}

    monkeypatch.setattr(study, "frames", frames)
    rebuilt = {"DUAL": {"base": deepcopy(book)}}
    monkeypatch.setattr(study, "launch", lambda *args: ({}, rebuilt, {}))
    args = (tmp_path, None, "prior", "middle", data, source, full)
    assert study.prefix(*args, source["signals"], day)["signals"] == 1
    with pytest.raises(ValueError, match="移除未来"):
        study.prefix(*args, [dict(day=at, digest="changed")], day)
    rebuilt["DUAL"]["base"]["curve"][0]["equity"] += .01
    with pytest.raises(ValueError, match="移除未来"):
        study.prefix(*args, source["signals"], day)
