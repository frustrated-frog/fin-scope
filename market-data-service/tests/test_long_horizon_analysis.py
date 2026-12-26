from datetime import date, datetime
import gzip
import json

import numpy as np
import pytest

from finscope_market_data.long_horizon import analysis, archive, desk, protocol, results, statistics
from finscope_market_data.paper import cross_experiment_archive as sealed


def test_holdout_starts_at_prior_equity_and_does_not_include_an_incomplete_month():
    days = list(protocol.dates(protocol.END))
    days = days[days.index(protocol.FIRST_SIGNAL) + 1:]
    spans = statistics.intervals(days)
    nav = np.ones(len(days) + 1)
    start, end = spans["holdout"]
    nav[start] = 1.25
    nav[-1] = 1.90
    assert statistics.change(nav, start, end) == pytest.approx(.52)
    series = statistics.monthly_excess(days, nav, np.ones_like(nav))
    assert len(series) == 23 and series[0] == pytest.approx(-.2)
    assert series[-1] == 0
    assert statistics.drawdown([1, .9, 1.4, .7, .9]) == pytest.approx(-.5)
    assert statistics.drawdown(nav[start:end + 1]) == pytest.approx(-.2)
    rolling = statistics.rolling(days, nav, np.ones_like(nav), np.ones_like(nav))
    assert rolling["count"] == 48 and rolling["last"]["end"] == "2026-11-30"
    assert rolling["aboveGoal"] == 0


def test_calendar_month_end_accepts_last_friday_when_remaining_days_are_closed():
    assert statistics.month_points(["2022-12-29", "2022-12-30"]) == [0, 2]
    assert statistics.month_points(["2022-12-29"]) == [0]
    assert not statistics.rolling(["2022-12-29"], [1, 1], [1, 1], [1, 1])["count"]


def test_paired_block_bootstrap_is_reproducible_corrected_and_rejects_degenerate_evidence():
    arrays = {k: np.linspace(-.01, .03, 23) for k in protocol.CANDIDATES}
    arrays["L2"] = np.ones(23)
    tests = statistics.paired_tests(arrays, iterations=200)
    assert tests == statistics.paired_tests(arrays, iterations=200)
    result = tests["L1"]
    assert 0 < result["p"] <= result["adjusted"] <= 1
    assert result["lower"] < result["mean"] < result["upper"]
    assert tests["L2"]["adjusted"] is None
    assert statistics.paired_tests({k: v[:17] for k, v in arrays.items()})["L1"]["mean"] is None
    arrays["L2"] = np.ones(20)
    with pytest.raises(ValueError):
        statistics.paired_tests(arrays)


def test_economics_data_quality_and_multiplicity_have_distinct_decisions():
    ok = dict(net=.2, pending=0)
    windows = dict(full=dict(ok), validation=dict(ok), holdout=dict(
        ok, matched=dict(median=.1), drawdown=-.05, stress=dict(friction=dict(ok), delay=dict(ok))))
    periods = dict(validation=dict(passive=.1), holdout=dict(passive=.1, passiveDrawdown=-.1))
    test = dict(months=23, adjusted=.17, lower=.002)
    assert analysis.gate("L1", windows, periods, test) == dict(state="OBSERVE", reasons=[], significant=False)
    assert analysis.gate("L4", windows, periods, test)["state"] == "EXPLORATORY"
    windows["holdout"]["stress"]["delay"]["net"] = 0
    assert analysis.gate("L1", windows, periods, test)["state"] == "REJECT"
    windows["full"]["pending"] = 2
    assert len(analysis.gate("L1", windows, periods, test)["reasons"]) == 2
    assert analysis.gate("L1", windows, {}, test)["state"] == "INCOMPLETE"


def test_publish_is_idempotent_and_rejects_changed_report_or_ledger(tmp_path):
    end = date(2022, 12, 30)
    study = dict(version=protocol.VERSION, dates=[protocol.FIRST_SIGNAL, str(end)],
                 coverage=dict(inputDigest=archive.fingerprint(archive.canonical({}))))
    assert results.read(tmp_path, end) is None
    initial = results.save(tmp_path, end, study, {}, {})
    assert results.save(tmp_path, end, study, {}, {}) == initial
    with pytest.raises(ValueError, match="不一致"):
        results.save(tmp_path, end, dict(study, changed=True), {}, {})
    saved = results.read(tmp_path, end, with_evidence=True)
    assert saved["study"] == study and saved["evidence"] == dict(sources={}, portfolios={})
    target = results.location(tmp_path, end)
    ledger = target / (saved["proof"] + ".json.gz")
    data = ledger.read_bytes()
    ledger.write_bytes(gzip.compress(b"{}"))
    with pytest.raises(ValueError, match="未通过核验"):
        results.read(tmp_path, end)
    ledger.write_bytes(data)
    path = target / "report.json"
    obj = json.loads(path.read_bytes())
    obj["result"]["study"]["version"] = "changed"
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="未通过核验"):
        results.read(tmp_path, end)


def test_currency_revision_keeps_previous_reports_read_only_and_never_masks_corrupt_new_ones(tmp_path):
    end = protocol.END
    path = tmp_path / "paper-trading.db"
    old = dict(version=protocol.PREVIOUS, dates=[protocol.FIRST_SIGNAL, str(end)],
               coverage=dict(inputDigest=sealed.digest({})))
    target = results.location(tmp_path, end, prior=True)
    blob = gzip.compress(b"{}")
    proof = archive.fingerprint(blob)
    archive.publish(target / (proof + ".json.gz"), blob)
    sealed.publish(target / "report.json", results.identity(end, prior=True), datetime.now(archive.ZONE),
                   dict(study=old, proof=proof))
    assert desk.report(path)["study"] == old
    assert results.read(tmp_path) is None
    with pytest.raises(ValueError, match="其他版本"):
        results.save(tmp_path, end, old, {}, {})
    current = dict(old, version=protocol.VERSION)
    results.save(tmp_path, end, current, {}, {})
    assert desk.report(path)["study"] == current
    assert desk.report(path, prior=True)["study"] == old
    (results.location(tmp_path, end) / "report.json").write_text("broken")
    with pytest.raises(ValueError, match="未通过核验"):
        desk.report(path)
    assert desk.report(path, prior=True)["study"] == old
