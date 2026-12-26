from copy import deepcopy
from datetime import datetime
import gzip
import json

import pytest

from finscope_market_data.long_horizon import income_protocol as spec, income_public, income_timing as timing
from finscope_market_data.long_horizon import income_timing_report as view, quality_archive
from finscope_market_data.paper import cross_experiment_archive as sealed


def fixture(root):
    directory = timing.folder(root)
    source = dict(digest="original", parts={})
    results = {}
    for name in spec.SPANS:
        rows, trials = [], []
        for index in (1, 2):
            proof = quality_archive.save_in(directory, {"index": index}, check_only=False)
            value = dict(net=.05, drawdown=-.03, pending=0, fills=1, exposure=.9, costRate=.01, basisGaps=0)
            base = {case: dict(value) for case in timing.CONTROLS.values()}
            rows.append(dict(proof=str(index), days=1, accounts={"BALANCED": base},
                             references={"510300": .04, "510880": .06, "512890": .03}))
            trials.append(dict(proof=proof, source=str(index),
                               accounts={k: dict(value, unresolved=0) for k in timing.GRID}))
        dates = ["2019-01-31", "2019-02-01"]
        source["parts"][name] = dict(launches=rows, dates=dates)
        split = dict(net=0., added=0., omitted=0., shared=0.)
        attribution = dict(full=split, annual={"2019": dict(split)}, positive=[], negative=[])
        checks = dict(accounts=20, controls=6, fills=20, priceChecks=20, accountDays=20)
        results[name] = dict(checks=checks, trials=trials, attribution=attribution,
                             summary=timing.summarize(name, rows, trials))
    return source, results


def test_optional_aggregate_is_bound_to_review_and_proof_with_local_failure(tmp_path):
    assert view.read(tmp_path, {}) is None
    parent, data = fixture(tmp_path)
    directory = timing.folder(tmp_path)
    sealed.publish(directory / "report.json", timing.identity(parent), datetime.now(), data)
    result = view.read(tmp_path, parent)
    assert result["study"] == parent["digest"] and not result["parts"]["past"]["explained"]
    assert "trials" not in result["parts"]["past"]
    with pytest.raises(ValueError):
        view.read(tmp_path, dict(parent, digest="changed"))
    (directory / (data["middle"]["trials"][0]["proof"] + ".json.gz")).write_bytes(b"bad")
    income_public.attach_timing(tmp_path, parent)
    assert parent["timingError"] and "openingStress" not in parent and parent["parts"]["middle"]["launches"]


def test_only_reconciled_controls_years_and_ledger_counts_can_pass(tmp_path):
    parent, data = fixture(tmp_path)
    for alter in (lambda p: p["trials"].pop(), lambda p: p["trials"][0].update(source="changed"),
                  lambda p: p["checks"].update(controls=5), lambda p: p["checks"].update(priceChecks=19),
                  lambda p: p["trials"][0]["accounts"]["cost2_day1"].update(net=.13),
                  lambda p: p["trials"][1]["accounts"]["cost2_day5"].update(costRate=float("nan")),
                  lambda p: p["summary"]["cost1_day1"].update(leads=False),
                  lambda p: p["attribution"]["annual"]["2019"].update(net=.01),
                  lambda p: p["attribution"].update(positive=[dict(code="000750", at="2019-02-01", pnl=12,
                                                                 contribution=-.01)])):
        changed = deepcopy(data["middle"])
        alter(changed)
        with pytest.raises(ValueError):
            view.part(tmp_path, "middle", parent["parts"]["middle"], changed)


def test_rights_explanation_needs_an_unsold_position_zero_credit_and_matching_reference():
    trades = [
        dict(kind="BUY", code="000750", day="2019-12-04", filled=2500),
        dict(kind="SELL", code="000750", day="2020-01-06", filled=0, planned=2500, opening=0, fee=0, gross=0,
             signal="2019-12-31", reason="NO_OPEN"),
        dict(kind="UNEXPLAINED", code="000750", day="2020-01-14", prior=5.26, reference=4.81, credited=0., bonus=0),
        dict(kind="SELL", code="000750", day="2020-02-05", filled=2500, signal="2020-01-23"),
    ]
    raw = gzip.compress(json.dumps(dict(base=dict(orders=trades))).encode())
    assert view.explained(raw, dict(base=dict(unresolved=1))) == 1
    assert view.explained(raw, dict(base=dict(unresolved=2))) == 0
    for i, attrs in ((2, dict(credited=1)), (2, dict(reference=4.83)), (1, dict(filled=100)),
                     (0, dict(day="2020-01-04")), (3, dict(filled=2400)), (1, dict(reason="LIMIT"))):
        wrong = deepcopy(trades)
        wrong[i].update(attrs)
        assert not view.rights(wrong)
    with pytest.raises(ValueError):
        view.explained(b"corrupt", dict(base=dict(unresolved=1)))
