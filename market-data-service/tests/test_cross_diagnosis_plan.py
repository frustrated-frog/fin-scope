import ast
import json
import os
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_cross_decay_feedback import CUTOFF, IndexOnly, sample, signal

from finscope_market_data.paper import cross_diagnosis as diagnosis
from finscope_market_data.paper import cross_diagnosis_plan as plan

NOW = CUTOFF


def prior():
    program = plan.cross_candidates.candidates()["disclosure"].model_dump(mode="json")
    dev = sample()
    return (
        {"parent": 46, "family": program["family"], "source": "daily"},
        {"programs": [program], "capital": 10000, "researchDate": "2026-12-11"},
        {
            "_recordedAt": "2026-12-12T18:00:00+08:00",
            "development": signal(dev),
            "dailyExecution": {"method": plan.DAILY, "development": dev, "holdout": {}},
        },
    )


def lead(stage="buy"):
    return {
        "diagnosis": {**diagnosis.RULES[stage], "metric": "NET", "stage": stage, "falsifier": diagnosis.FALSIFIER}
    }


@pytest.mark.parametrize("stage", ["buy", "carry", "sell"])
def test_child_leaves_the_entire_parent_function_and_contract_in_place(stage):
    program = prior()[1]["programs"][0]
    child = plan.child_program(deepcopy(program), lead(stage)["diagnosis"])
    assert child["code"].startswith(program["code"])
    assert child["code"].count("revision_check(") == 1
    assert {k for k in program if program[k] != child[k]} == {
        "name",
        "code",
        "hypothesis",
        "adaptation",
        "falsifier",
        "controlDescription",
    }
    ast.parse(child["code"])


def test_only_fresh_continuing_positions_can_be_vetoed_and_absent_data_is_unknown():
    row = {"rows": {"A": {"return_1": -0.01}}}
    held = {"price": 9, "averageCost": 10, "stale": False}
    assert plan._buy(row, "A", None) is True
    assert plan._buy(row, "B", None) is None
    assert plan._buy(row, "A", held) is False
    assert plan._carry(row, "A", held) is True
    assert plan._sell(row, "A", held) is True
    assert plan._sell(row, "B", held) is None
    assert plan._carry(row, "B", {**held, "averageCost": None}) is None
    for check in (plan._carry, plan._sell):
        assert check(row, "A", None) is False
        assert check(row, "A", {**held, "stale": True}) is False
    row["rows"]["A"]["return_1"] = 0
    assert plan._buy(row, "A", None) and not plan._sell(row, "A", held)


def test_freeze_is_idempotent_and_no_holdout_can_reselect_a_hypothesis(tmp_path, monkeypatch):
    lab = SimpleNamespace(path=tmp_path / "paper.db", index_store=IndexOnly(tmp_path))
    source = prior()
    saved = plan.seal(lab, source, NOW)
    assert saved["result"]["window"] == 20
    assert saved["result"]["plan"]["metric"] == "NET"
    assert saved["result"]["plan"]["basis"]["diagnosis"]["stage"] == "carry"
    source[2]["dailyExecution"]["holdout"] = {"net": -100000}
    lab.index_store.late = True
    assert plan.seal(lab, source, NOW + timedelta(days=2)) == saved
    assert lab.index_store.reads == 1
    with pytest.raises(ValueError, match="变化"):
        plan.seal(lab, source, NOW - timedelta(seconds=1))
    monkeypatch.setattr(plan.engine, "SELL_TAX", 0)
    with pytest.raises(ValueError, match="变化"):
        plan.seal(lab, source, NOW + timedelta(days=1))
    file = plan.folder(tmp_path, 46) / "plan.json"
    file.write_text(json.dumps({**saved, "createdAt": "2020-01-01"}))
    with pytest.raises(ValueError, match="校验"):
        plan.seal(lab, source, NOW)


def test_existing_plan_can_only_pin_identical_inputs_available_at_freeze(tmp_path):
    lab = SimpleNamespace(path=tmp_path / "paper.db", index_store=IndexOnly(tmp_path))
    source = prior()
    dev = source[2]["dailyExecution"]["development"]
    marks = dev.pop("positionLedger")
    path = plan.ledger.archive_path(tmp_path, 46, "DISCLOSURE", "development", dev)
    path.parent.mkdir()
    path.write_text(json.dumps(marks))
    os.utime(path, (NOW.timestamp() - 1,) * 2)
    saved = plan.seal(lab, source, NOW)
    inputs = plan.folder(tmp_path, 46) / "development.json"
    inputs.unlink()
    later = NOW + timedelta(days=2)
    os.utime(path, (NOW.timestamp() + 1,) * 2)
    with pytest.raises(ValueError, match="冻结前"):
        plan.seal(lab, source, later)
    os.utime(path, (NOW.timestamp() - 1,) * 2)
    lab.index_store.late = True
    with pytest.raises(ValueError, match="假设"):
        plan.seal(lab, source, later)
    assert not inputs.exists()
    lab.index_store.late = False
    original_prices = lab.index_store.research_prices

    def changed_open(*args, **kwargs):
        prices = original_prices(*args, **kwargs)
        prices[plan.BENCHMARK][list(marks)[1]] = (100.01, 100, "NONE", 1000)
        return prices

    lab.index_store.research_prices = changed_open
    with pytest.raises(ValueError, match="变化"):
        plan.seal(lab, source, later)
    assert not inputs.exists()
    lab.index_store.research_prices = original_prices
    assert plan.seal(lab, source, later) == saved
    pinned = plan.archive.read(inputs, {"plan": saved["digest"]})
    assert pinned["createdAt"] == later.isoformat()
    assert pinned["result"]["positions"] == marks
    assert list(pinned["result"]["benchmark"]) == list(marks)
    path.unlink()
    lab.index_store = None
    assert plan.seal(lab, source, later) == saved
    assert "positionLedger" not in dev
    pinned["result"]["benchmark"].clear()
    inputs.write_text(json.dumps(pinned))
    with pytest.raises(ValueError, match="校验"):
        plan.seal(lab, source, later)


def test_missing_diagnosis_or_unavailable_parent_do_not_create_plans(tmp_path, monkeypatch):
    lab = SimpleNamespace(path=tmp_path / "paper.db", index_store=IndexOnly(tmp_path))
    monkeypatch.setattr(plan.cross_decay_feedback, "development", lambda *a, **kw: [])
    with pytest.raises(ValueError, match="假设"):
        plan.seal(lab, prior(), NOW)
    with pytest.raises(ValueError, match="冻结时点"):
        plan.seal(lab, prior(), NOW - timedelta(days=8))
    assert not list(tmp_path.iterdir())
