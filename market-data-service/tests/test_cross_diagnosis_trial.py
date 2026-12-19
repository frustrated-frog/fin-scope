from copy import deepcopy

import pytest

from finscope_market_data.paper import cross_diagnosis_trial as trial
from finscope_market_data.paper.cross_daily_execution import DailyTape
from finscope_market_data.providers.tdx_package import TdxDailyPackageService

FIRST, LAST = "2026-11-02", "2026-11-03"


def history():
    main = {
        "net": 0.01,
        "fees": 5,
        "fills": 1,
        "maximumDrawdown": 0.01,
        "unresolvedActionDays": 0,
        "staleMarks": 0,
        "missingRaw": 0,
    }
    order = {
        "at": LAST + "T09:30:00",
        "action": "成交",
        "code": "600001",
        "side": "BUY",
        "price": 11,
        "quantity": 100,
        "fee": 5,
    }
    phase = {
        "start": FIRST,
        "end": LAST,
        "days": 2,
        "capital": 10000,
        "benchmark": 0.01,
        "strategy": dict(main),
        "control": dict(main),
        "orders": [dict(order)],
        "controlOrders": [dict(order)],
        "curve": [[FIRST, 1, 1], [LAST, 1.01, 1.01]],
        "indexCurve": {FIRST: 1, LAST: 1.01},
    }
    tape = {"method": trial.plan.DAILY, "participation": 0.01, "unavailableDates": {}}
    phases = {key: {"decisions": {FIRST: [{}, {"600001": 0.3}]}, "distinctDecisions": 1} for key in trial.PHASES}
    for key in trial.PHASES:
        tape[key] = deepcopy(phase)
    session = {"weights": {"600001": 0.3}, "control": {"600001": 0.3}, "ready": ["600001"]}
    return {"dailyExecution": tape, "selection": {"sessions": {FIRST: session}}, **phases}


@pytest.mark.parametrize(
    "case", ["dates", "index", "weight", "universe", "fees", "fills", "curve", "cash", "tape", "rate"]
)
def test_replay_requires_the_same_parent_account_and_screens(case):
    parent, row = history(), history()
    trial.validate(parent, row)
    sample = row["dailyExecution"]["holdout"]
    session = row["selection"]["sessions"][FIRST]
    if case == "dates":
        sample["start"] = LAST
    elif case == "index":
        sample["indexCurve"][FIRST] = 0.91
    elif case == "weight":
        session["control"] = {}
    elif case == "universe":
        session["ready"].append("600002")
    elif case == "fees":
        sample["control"]["fees"] = 0
    elif case == "fills":
        sample["controlOrders"][0]["quantity"] += 100
    elif case == "curve":
        sample["curve"][1][2] = 1
    elif case == "cash":
        sample["strategy"]["unresolvedActionDays"] = 1
    elif case == "rate":
        row["dailyExecution"]["participation"] = 0.1
    else:
        row["dailyExecution"]["unavailableDates"][FIRST] = "缺失"
    with pytest.raises(ValueError):
        trial.validate(parent, row)


@pytest.mark.parametrize("condition", ["changed", "identical", "missing", "untriggered", "replicates"])
def test_exploratory_admission_needs_observed_effects_on_both_intervals_even_for_a_loss(condition):
    row = history()
    for key in trial.PHASES:
        phase = row["dailyExecution"][key]
        phase["strategy"]["net"] = -0.01
        phase["matchesOriginalControl"] = condition == "replicates"
        if condition != "identical" or key == "development":
            phase["orders"][0]["quantity"] += 100
    checks = {} if condition == "missing" else {FIRST: {"600001": condition != "untriggered"}}
    frozen = {"plan": {"metric": "NET", "comparator": "PARENT"}, "capital": 10000}
    trial.assess(row, frozen, checks)
    assert (row["paperTier"] == "EXPLORATORY") == (condition == "changed")
    test = row["revisionTest"]["holdout"]
    if condition == "changed":
        assert test["netGap"] == -200 and test["met"] is False
    elif condition != "replicates":
        assert "reason" in test and "met" not in test


def test_replay_never_replaces_bad_local_files_or_fetches_missing_days(tmp_path, monkeypatch):
    monkeypatch.setattr(TdxDailyPackageService, "fetch", lambda *_: pytest.fail("不得访问外部提供商"))
    root = tmp_path / "paper-cross-daily-packages"
    root.mkdir()
    file = root / (FIRST.replace("-", "") + ".zip")
    file.write_bytes(b"broken")
    tape = DailyTape(tmp_path, [FIRST, LAST], {"600001": [FIRST, LAST]}, local_only=True)
    assert set(tape.errors) == {FIRST, LAST}
    assert file.read_bytes() == b"broken" and list(root.iterdir()) == [file]


def test_retry_reuses_the_fixed_plan_preserves_failures_and_runs_no_guest_after_success(tmp_path, monkeypatch):
    from types import SimpleNamespace

    lab = SimpleNamespace(path=tmp_path / "paper.db")
    lab.path.touch()
    prior = {}, {}, history()
    sealed = {"digest": "locked"}
    attempts = []
    monkeypatch.setattr(trial.plan, "parent", lambda *_: prior)
    monkeypatch.setattr(trial.plan, "seal", lambda *_: sealed)

    def replay(_, source, plan):
        assert plan == sealed and source is prior
        attempts.append(1)
        if len(attempts) == 1:
            raise trial.cross_revision.IncompleteRevision(
                {"development": {"openingGaps": {"A": [FIRST]}, "unresolved": []}}
            )
        return history()

    monkeypatch.setattr(trial, "replay", replay)
    with pytest.raises(ValueError, match="开盘缺 1"):
        trial.run(lab, 45)
    directory = trial.plan.folder(tmp_path, 45)
    assert not (directory / "history.json").exists()
    (path,) = directory.glob("blocked-*.json")
    failure = trial.archive.read(path, {"plan": "locked"})
    assert failure["result"]["gaps"]["development"]["openingGaps"] == {"A": [FIRST]}
    _, second = trial.run(lab, 45)
    assert trial.run(lab, 45) == (sealed, second)
    assert len(attempts) == 2 and path.exists()


def test_frozen_list_keeps_order_and_reports_recomputed_rank_drift(tmp_path):
    screen = trial.plan.cross_candidates.candidates()["recovery"].screen
    day = {"candidates": ["A", "B"], "universe": 3, "ready": ["A", "B"]}
    previous = {"rule": screen.model_dump(mode="json"), "sessions": {FIRST: day}}
    selection = trial.FrozenList(tmp_path, screen, previous)
    rows = {k: {"avg_amount_20": v * 1e8} for k, v in zip("ABC", [1, 2, 3], strict=True)}
    frame = selection.shortlist(rows, FIRST)
    selection.complete({FIRST: frame})
    assert list(frame) == ["A", "B"]
    assert selection.reranked == [FIRST]
    assert selection.sessions[FIRST] == day
    with pytest.raises(ValueError, match="覆盖"):
        selection.shortlist({"A": {}}, FIRST)
    with pytest.raises(ValueError, match="不完整"):
        selection.shortlist({"A": {}, "C": {}, "D": {}}, FIRST)
    with pytest.raises(ValueError, match="初筛规则"):
        trial.FrozenList(tmp_path, screen, {**previous, "rule": {}})


def test_one_unreconciled_window_blocks_admission_but_keeps_the_independent_valid_window():
    parent, row = history(), history()
    row["dailyExecution"]["development"]["controlOrders"][0]["quantity"] = 1
    row["dailyExecution"]["holdout"]["orders"][0]["quantity"] = 200
    row["dailyExecution"]["holdout"]["strategy"]["net"] = -0.03
    with pytest.raises(trial.FailedComparison) as error:
        trial.checked_intervals(
            parent, row, {"plan": {"metric": "NET"}, "capital": 10000}, {FIRST: {"600001": True}}
        )
    phases = error.value.phases
    assert "委托" in phases["development"]["reason"]
    assert set(phases["development"]) == {"reason"}
    assert phases["holdout"]["test"]["netGap"] == -400
    assert phases["holdout"]["test"]["met"] is False
    assert "paperTier" not in row


def test_daily_coverage_only_fills_verified_empty_dates_and_never_replaces_prior_terms(tmp_path, monkeypatch):
    from types import SimpleNamespace

    lab = SimpleNamespace(path=tmp_path / "paper.db", index_store=None)
    review = trial.EmptyDates(lab, [FIRST, LAST])
    review.tape.rights["A"] = []
    monkeypatch.setattr(review.tape, "full_history", lambda *_: None)
    monkeypatch.setattr(review.tape, "actions", lambda code, day: [] if day == FIRST else [{"ex_date": LAST}])
    tape = DailyTape(tmp_path, [FIRST, LAST], {}, local_only=True, action_review=review)
    assert tape.actions("A", FIRST) == []
    assert tape.actions("A", LAST) is None
    assert set(review.confirmed) == {FIRST + "/A"} and review.unresolved == [LAST + "/A"]
    terms = [{"ex_date": LAST, "dividend_per_share": 0.09}]
    tape.rights["A"] = [(FIRST, LAST, terms, set())]
    assert tape.actions("A", LAST) == terms
    assert len(review.unresolved) == 1
