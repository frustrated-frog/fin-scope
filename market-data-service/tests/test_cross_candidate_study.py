import json

import pytest

from finscope_market_data.paper import cross_candidate_study as study, cross_candidates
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
               selection=dict(mode="MARKET_DAILY", names={}),
               development=dict(distinctDecisions=1), holdout=dict(distinctDecisions=1, end="2026-12-11"))
    result = dict(asOf="2026-12-11", image="sha256:" + "1" * 64, studies={program.family: row})
    return request, result, row


def test_one_research_job_two_new_empty_books(tmp_path):
    lab = PaperLab(tmp_path / "test.db", None)
    request, result, row = fixture()
    job = study.register(lab, request, result)
    assert study.register(lab, request, result) == job
    assert [v["control"] for v in row["versions"]] == [False, True]
    with lab.db() as db:
        accounts = db.execute("SELECT book,spec FROM paper_account JOIN paper_version USING(id)").fetchall()
        assert len(accounts) == 2
        for book, spec in accounts:
            assert json.loads(book)["cash"] == 10000 and not json.loads(book)["positions"]
            assert json.loads(spec)["origin"] == request["origin"]
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()


@pytest.mark.parametrize("field,value", [("net", .02), ("net", None), ("staleMarks", 1),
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
