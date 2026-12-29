import json
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_cross_diagnosis_trial import FIRST, history

from finscope_market_data.paper import cross_diagnosis as diagnosis
from finscope_market_data.paper import cross_diagnosis_books as books
from finscope_market_data.paper import cross_live
from finscope_market_data.paper.lab import PaperLab


@pytest.fixture
def experiment(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", None)
    with lab.db() as db:
        lab.jobs.schema(db)
    original = books.plan.cross_candidates.candidates()["disclosure"].model_dump(mode="json")
    rule = {**diagnosis.RULES["buy"], "stage": "buy", "falsifier": diagnosis.FALSIFIER}
    candidate = books.plan.child_program(original, rule)
    funding = {"amount": 10000, "reason": "独立研究"}
    parent = history()
    parent["funding"] = funding
    request = {
        "programs": [original],
        "direction": {"pool": "MARKET_DAILY"},
        "capital": 10000,
        "researchDate": "2026-11-03",
        "researchSource": {"id": "disclosure"},
        "crossSection": True,
        "portfolioAware": True,
        "dynamicUniverse": True,
    }
    identity = {"parent": 46, "family": original["family"], "image": "sha256:" + "a" * 64, "source": "daily"}
    prior = identity, request, parent
    folder = books.plan.folder(tmp_path, 46)
    date = datetime.fromisoformat("2025-02-03T01:20:30+08:00")
    frozen = {
        "candidate": candidate,
        "window": 20,
        "capital": 10000,
        "through": request["researchDate"],
        "criterion": "20 个共同收益日",
        "plan": {"parent": 46, "metric": "NET", "comparator": "PARENT", "basis": {"diagnosis": rule}},
    }
    sealed = books.archive.publish(folder / "plan.json", identity, date, frozen)
    row = deepcopy(parent)
    for phase in books.trial.PHASES:
        item = row["dailyExecution"][phase]
        row[phase]["end"] = item["end"]
        item["orders"][0]["quantity"] = 200
        item["strategy"]["net"] = -0.03
    row.update(family=original["family"], revisionOf={"job": 46}, portfolioAware=True, versions=[])
    row["selection"]["mode"] = "MARKET_DAILY"
    books.trial.assess(row, frozen, {FIRST: {"600001": True}})
    saved = books.archive.publish(folder / "history.json", {"plan": sealed["digest"]}, date, row)
    monkeypatch.setattr(books.plan, "parent", lambda *_: prior)
    monkeypatch.setattr(books.plan, "seal", lambda *_: sealed)
    monkeypatch.setattr(books, "image_id", lambda: identity["image"])
    return lab, prior, sealed, saved


def test_only_registers_one_new_pair_and_uses_original_code_for_the_control(experiment):
    lab, prior, sealed, _ = experiment
    job = books.register(lab, 46)
    assert books.register(lab, 46) == job
    with lab.db() as db:
        pairs = db.execute("""
            SELECT a.started, v.spec, a.book, t.tier, t.control FROM paper_version v JOIN paper_account a USING(id)
            JOIN paper_simulation_tier t ON t.version=v.id ORDER BY t.control
        """).fetchall()
        assert len(pairs) == 2 and pairs[0][0] == pairs[1][0]
        for started, spec, raw, tier, control in pairs:
            assert tier == "EXPLORATORY"
            book = json.loads(raw)
            assert not book["positions"] and book["cash"] == 10000 and "control" not in book
            assert book["diagnosisTrial"]["days"] == {}
            assert book["diagnosisTrial"]["plan"] == sealed["digest"]
            rule = json.loads(spec)["rule"]
            assert rule["crossControl"] == control and rule.get("crossParentControl", False) == control
            assert rule["code"] == (prior[1]["programs"][0] if control else sealed["result"]["candidate"])["code"]
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0


def test_failed_second_step_rolls_back_all_new_versions(experiment, monkeypatch):
    lab, *_ = experiment

    def fail(*args):
        raise ValueError("登记失败")

    monkeypatch.setattr(books, "attach", fail)
    with pytest.raises(ValueError, match="登记失败"):
        books.register(lab, 46)
    with lab.db() as db:
        for table in ("paper_job", "paper_version", "paper_account", "paper_simulation_tier", "paper_walk_result"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("case", ["same", "image", "plan", "unobserved", "wrong-gap"])
def test_invalid_history_never_creates_a_pair(experiment, case, monkeypatch):
    lab, _, _, saved = experiment
    row = saved["result"]
    if case == "image":
        monkeypatch.setattr(books, "image_id", lambda: "different")
    elif case == "plan":
        row["revisionTest"]["metric"] = "FEES"
    elif case == "unobserved":
        row["revisionEffect"]["holdout"]["hits"] = 0
    elif case == "wrong-gap":
        row["revisionTest"]["holdout"]["netGap"] = 12
    else:
        row["dailyExecution"]["development"]["orders"][0]["quantity"] = 100
    monkeypatch.setattr(books.archive, "read", lambda *_: saved)
    with pytest.raises(ValueError):
        books.register(lab, 46)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 0


def test_only_new_books_capture_bounded_preopening_evidence():
    guest = SimpleNamespace(revision_checks={FIRST: {"A": True, "B": False, "C": None}})
    rows = {"A": {"return_1": -0.1}}
    raw = {"A": SimpleNamespace(close=10.0)}
    book = {
        "crossTargets": {},
        "positions": {"600001": {}},
        "crossPlan": {
            "day": "2026-11-03",
            "frozen": FIRST + "T18:00:00+08:00",
            "orders": 1,
            "targetExecution": True,
        },
    }
    untouched = deepcopy(book)
    cross_live.record_trial_decision(book, rows, raw, FIRST, guest)
    assert book == untouched
    book["diagnosisTrial"] = {"window": 2, "days": {}, "control": False}
    cross_live.record_trial_decision(book, rows, raw, FIRST, guest)
    days = book["diagnosisTrial"]["days"]
    assert days[FIRST]["checks"] == {"hits": 1, "checked": 2, "missing": 1}
    assert days[FIRST]["codes"] == ["600001"]
    with pytest.raises(ValueError, match="改写"):
        cross_live.record_trial_decision(book, {}, raw, FIRST, guest)
    cross_live.record_trial_decision(book, rows, raw, "2026-11-03", guest)
    cross_live.record_trial_decision(book, rows, raw, "2026-11-04", guest)
    assert len(days) == 2 and "checks" not in days["2026-11-03"]


def test_weekend_opening_does_not_use_fridays_signal(experiment, monkeypatch):
    lab = experiment[0]
    books.register(lab, 46)
    with lab.db() as db:
        db.execute("UPDATE paper_account SET started='2026-12-20T01:40:00+08:00'")
    rows = cross_live.accounts(lab)
    assert len(rows) == 2
    monkeypatch.setattr(
        cross_live.alpha_forward_prices, "equity_session", lambda *_: pytest.fail("不可使用冻结前收盘")
    )
    for stamp in ("2026-12-20T08:30:00+08:00", "2026-12-21T09:15:00+08:00"):
        cross_live.evening(lab, rows, datetime.fromisoformat(stamp))
