import json
from datetime import datetime, timedelta

import pytest

from finscope_market_data.paper import cross_candidate_study as study, cross_candidates, daily_python
from finscope_market_data.paper.lab import PaperLab


def fixture():
    program = cross_candidates.candidates()["leader"]
    terms = dict(amount=10000, reason="两组均使用万元")
    request = study.research_request(program, "leader", "2026-12-11", terms)
    execution = {}
    for phase in ("development", "holdout"):
        metrics = dict(fills=3, fees=6., unresolvedActionDays=0, staleMarks=0, missingRaw=0, maximumDrawdown=.03)
        execution[phase] = dict(strategy=dict(metrics, net=.03), control=dict(metrics, net=.01), benchmark=.02,
                                curve=[["2026-12-11", 1.03, 1.01]], indexCurve={"2026-12-11": 1.02},
                                orders=[], controlOrders=[])
    row = dict(dailyExecution=execution, versions=[], portfolioAware=True, funding=terms,
               selection=dict(mode="MARKET_DAILY", names={}, rule=program.screen.model_dump(mode="json")),
               development=dict(distinctDecisions=1), holdout=dict(distinctDecisions=1, end="2026-12-11"))
    row.update({k: v for k, v in request["programs"][0].items() if k != "code"})
    result = dict(asOf="2026-12-11", image="sha256:" + "1" * 64, funding={program.family: terms},
                  studies={program.family: row})
    return request, result, row


def test_one_research_job_two_new_empty_books(tmp_path):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = fixture()
    job = study.register(lab, request, result)
    assert study.register(lab, request, result) == job
    assert [v["control"] for v in row["versions"]] == [False, True]
    assert {v["paperTier"] for v in lab.catalog()} == {"CORE"}
    with lab.db() as db:
        accounts = db.execute("SELECT book,spec FROM paper_account JOIN paper_version USING(id)").fetchall()
        assert len(accounts) == 2
        for book, spec in accounts:
            assert json.loads(book)["cash"] == 10000 and not json.loads(book)["positions"]
            assert json.loads(spec)["origin"] == request["origin"]
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()


@pytest.mark.parametrize("field,value", [("net", None), ("staleMarks", 1),
                                         ("fills", 0), ("unresolvedActionDays", 1), ("missingRaw", 1)])
def test_ineligible_stays_historical(tmp_path, field, value):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = fixture()
    row["dailyExecution"]["holdout"]["strategy"][field] = value
    assert study.concerns(row)
    study.register(lab, request, result)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_walk_result").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM paper_version").fetchone()


@pytest.mark.parametrize("net", [.02, .01, -.15])
def test_exploration_keeps_both_frozen_books_out_of_leaders(tmp_path, net):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = fixture()
    row["dailyExecution"]["holdout"]["strategy"]["net"] = net
    job = study.register(lab, request, result)
    assert row["tierReasons"] and row["paperTier"] == "EXPLORATORY"
    accounts = lab.catalog()
    assert [(a["researchJob"], a["isControl"]) for a in accounts] == [(job, True), (job, False)]
    assert all(a["paperTier"] == "EXPLORATORY" and a["book"]["cash"] == 10000 for a in accounts)
    with lab.db() as db:
        cutoff = max(datetime.now(study.SHANGHAI), datetime.fromisoformat("2026-12-14T15:00:00+08:00")) + timedelta(days=1)
        assert daily_python.dynamic_revisions(db, cutoff, leaders=True) == ({}, {})
        main = accounts[1]["id"]
        versions, _ = daily_python.dynamic_revisions(db, cutoff)
        assert versions[main]["paperTier"] == "EXPLORATORY" and not versions[main]["forward"]
        for i in range(12):
            task = db.execute("INSERT INTO paper_job(state,request,created) VALUES('DONE',?,'2026-12-12')",
                              (json.dumps(request),)).lastrowid
            study.cross_job.save(db, task, dict(studies={}))
        stamp = (cutoff - timedelta(hours=1)).isoformat()
        point = dict(at=stamp, equity=9950, events=[dict(action="成交", fee=5)])
        db.execute("INSERT INTO paper_point VALUES(?,?,?)", (main, stamp, json.dumps(point)))
        versions, _ = daily_python.dynamic_revisions(db, cutoff)
        assert versions[main]["forward"][0]["fees"] == 5
        assert set(versions) == {main}


def test_enroll_prior_study_atomic_repeat_preserves_paused_book(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = fixture()
    row["dailyExecution"]["development"]["strategy"]["net"] = -.06
    with lab.db() as db:
        lab.jobs.schema(db)
        job = db.execute("INSERT INTO paper_job(state,request,created,auto_key) VALUES('DONE',?,'2026-12-12',?)",
                         (json.dumps(request), study.candidate_key(request))).lastrowid
        study.cross_job.save(db, job, result)
    monkeypatch.setattr(study, "image_id", lambda: "other")
    with pytest.raises(ValueError, match="不匹配"):
        study.enroll_archived(lab, [job])
    monkeypatch.setattr(study, "image_id", lambda: result["image"])
    with pytest.raises(ValueError, match="已完成"):
        study.enroll_archived(lab, [job, 999])
    assert not lab.catalog()
    enrolled = study.enroll_archived(lab, [job, job])
    assert enrolled[job][0] == "EXPLORATORY"
    lab.transition(enrolled[job][1][0]["id"], "PAUSED")
    before = lab.catalog()
    assert study.enroll_archived(lab, [job]) == enrolled
    assert lab.catalog() == before
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()


def test_research_only_does_not_create_accounts(tmp_path):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, _ = fixture()
    request["researchOnly"] = True
    with pytest.raises(ValueError, match="允许模拟"):
        study.register(lab, request, result)
    assert not lab.catalog()


def test_bad_control_or_missing_benchmark_or_identical_arms_never_open(tmp_path):
    for case in ("control", "benchmark", "identical"):
        lab = PaperLab(tmp_path / (case + ".db"), None)
        request, result, row = fixture()
        row["dailyExecution"]["holdout"]["strategy"]["net"] = -.02
        if case == "control":
            row["dailyExecution"]["development"]["control"]["missingRaw"] = 1
        elif case == "benchmark":
            row["dailyExecution"]["holdout"]["benchmark"] = None
        else:
            row["holdout"]["distinctDecisions"] = 0
        study.register(lab, request, result)
        assert row["paperTier"] is None and not lab.catalog()


def test_registration_rolls_back_both_arms_on_partial_failure(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, _ = fixture()
    original = lab.open_account

    def fail_on_control(db, version, spec):
        if spec.rule.crossControl:
            raise ValueError("对照失败")
        original(db, version, spec)

    monkeypatch.setattr(lab, "open_account", lambda db, version, spec, **kw: fail_on_control(db, version, spec))
    with pytest.raises(ValueError, match="对照失败"):
        study.register(lab, request, result)
    with lab.db() as db:
        for table in ("paper_job", "paper_account", "paper_version"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()


def test_latest_candidate_remains_visible_after_new_daily_jobs(tmp_path):
    lab = PaperLab(tmp_path / "test.db", None)
    with lab.db() as db:
        lab.jobs.schema(db)
        for i in range(7):
            key = f"daily-candidate:{i}" if i < 2 else f"other:{i}"
            request = dict(crossSection=True, researchDate="2026-12-11", researchSource=dict(id="leader"))
            db.execute("INSERT INTO paper_job(state,auto_key,request,created) VALUES('DONE',?,?,?)",
                       (key, json.dumps(request), "2026-12-12"))
    assert [row["id"] for row in study.cross_job.reports(lab.jobs)] == [7, 6, 5, 4, 3, 2]


def flow_fixture(key="inflow"):
    _, result, row = fixture()
    program = study.load_candidate(None, key, None)
    request = study.research_request(program, key, result["asOf"], row["funding"])
    row.update({k: v for k, v in request["programs"][0].items() if k != "code"})
    row["selection"].update(rule=program.screen.model_dump(mode="json"), sessions={})
    row["validation"] = dict(mechanism=key, blocks=[])
    result["studies"] = {program.family: row}
    result["funding"] = {program.family: row["funding"]}
    row["execution"] = row.pop("dailyExecution")
    for sample in row["execution"].values():
        sample.update(openingGaps={}, actionErrors={}, unresolved=[], tradeReview={"trades": [], "switches": []},
                      controlReview={"trades": [], "switches": []})
        for side in ("strategy", "control"):
            sample[side].update(meanExposure=.3)
    row["execution"]["method"] = study.cross_mechanism_study.METHOD
    return request, result, row


@pytest.mark.parametrize("key,value", [("openingGaps", {"600000": ["2026-12-10"]}),
                                       ("unresolved", ["2026-12-10/600000"]),
                                       ("actionErrors", {"600000": "UNKNOWN"})])
def test_minute_data_gaps_block_admission_before_writing(tmp_path, key, value):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = flow_fixture()
    row["execution"]["development"][key] = value
    assert not study.cross_enrollment.assess(row)[0]
    with pytest.raises(ValueError, match="仅保留本地诊断"):
        study.register(lab, request, result)
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_job").fetchone()
        assert not db.execute("SELECT 1 FROM paper_account").fetchone()


def test_minute_pair_keeps_one_frozen_signal_and_on_demand_trades(tmp_path):
    from finscope_market_data.paper import cross_trial_report
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = flow_fixture()
    job = study.register(lab, request, result)
    assert job == study.register(lab, request, result)
    with lab.db() as db:
        rules = [json.loads(spec)["rule"] for spec, in db.execute("SELECT spec FROM paper_version")]
        assert len(rules) == 2 and all(rule["crossSignalSet"] == "FLOW_V1" for rule in rules)
        assert {rule["crossControl"] for rule in rules} == {True, False}
    view = study.cross_job.reports(lab.jobs, job)[0]["studies"][0]
    assert view["hasTrial"] and not view["validation"]["forward"]["windows"]
    assert "trades" not in view["execution"]["holdout"]["tradeReview"]
    report = cross_trial_report.report(lab, job, "holdout", "minute")
    assert [r["net"] for r in report["rows"]] == [.03, .01]
    with pytest.raises(ValueError, match="日线近似"):
        cross_trial_report.report(lab, job, "holdout", "daily")


def test_flow_evening_supply_failure_is_neither_exit_nor_consumed_plan(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from finscope_market_data.paper import cross_live
    store = SimpleNamespace(daily_history_as_of=lambda *args: [])
    lab = PaperLab(tmp_path / "test.db", None, index_store=store)
    request, result, _ = flow_fixture()
    study.register(lab, request, result)
    stamp = datetime.fromisoformat("2026-12-14T18:00:00+08:00")
    with lab.db() as db:
        db.execute("UPDATE paper_account SET started=?", (stamp.isoformat(),))
    monkeypatch.setattr(cross_live.alpha_forward_prices, "equity_session", lambda *a: ({}, None))
    monkeypatch.setattr(cross_live, "validation_additions", lambda *a: {})
    panel = SimpleNamespace(index={}, rows=lambda day: {"600001": {"avg_amount_20": 1e9}})
    monkeypatch.setattr(cross_live, "CrossPanel", lambda *a, **kw: panel)
    attempts = []

    async def missing(root, day, frame, *args):
        attempts.append(day)
        return dict(screened=len(frame), complete=0, dates=[])

    monkeypatch.setattr(cross_live.cross_flows, "prospective", missing)
    cross_live.evening(lab, cross_live.accounts(lab), stamp)
    assert attempts == ["2026-12-14"]
    for account in cross_live.accounts(lab):
        book = json.loads(account["book"])
        assert not book.get("crossPeriod") and not book.get("crossPlan")
        assert "资金流" in account["status"] and book["flowCoverage"]["complete"] == 0


def test_live_halt_uses_fresh_status_for_new_books_only_and_shares_one_lookup(tmp_path, monkeypatch):
    from finscope_market_data.paper import cross_live
    from finscope_market_data.providers.baostock_suspensions import BaostockSuspensionProvider, FIELDS

    lab = PaperLab(tmp_path / "test.db", None)
    current, archive, _ = flow_fixture()
    previous, legacy, _ = fixture()
    study.register(lab, previous, legacy)
    study.register(lab, current, archive)
    day = datetime.fromisoformat("2026-12-11").date()
    cache, requests = {}, []
    book = {"positions": {"600001": {}}}

    def fetch(provider, symbol, when):
        requests.append((symbol, when))
        return dict(fields=list(FIELDS), rows=[[str(when), "sh.600001", "10", "10", "10", "10", "", "", "3", "0"]])

    monkeypatch.setattr(BaostockSuspensionProvider, "fetch", fetch)

    def marks(version):
        return cross_live.prospective_suspensions(lab, version["id"], book, {}, day, cache)

    assert marks(legacy["studies"]["RESIDUAL"]["versions"][0]) == {}
    assert not requests
    for leg in archive["studies"]["RESIDUAL"]["versions"]:
        assert marks(leg)["600001"]["close"] == 10.
    assert requests == [("600001.SH", day)]
    assert marks(legacy["studies"]["RESIDUAL"]["versions"][1]) == {}


@pytest.mark.parametrize("key,signal", [("migration", "MIGRATION_V1"), ("contracts", "CONTRACTS_V1")])
def test_specialized_inputs_are_pinned_for_both_legs_and_isolated_from_generic_replays(tmp_path, key, signal):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = flow_fixture(key)
    job = study.register(lab, request, result)
    with lab.db() as db:
        rules = [json.loads(spec)["rule"] for spec, in db.execute("SELECT spec FROM paper_version")]
        assert len(rules) == 2 and all(rule["crossSignalSet"] == signal for rule in rules)
        assert {rule["crossControl"] for rule in rules} == {True, False}
        cutoff = max(datetime.now(study.SHANGHAI), datetime.fromisoformat("2026-12-14T18:00:00+08:00")) + timedelta(days=1)
        assert daily_python.dynamic_revisions(db, cutoff) == ({}, {})
    assert study.register(lab, request, result) == job
