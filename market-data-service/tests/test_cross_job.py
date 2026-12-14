from contextlib import nullcontext
from datetime import date
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.paper import cross_job
from finscope_market_data.paper.cross_protocol import BRIEFS, CrossProgram
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.research import Program


def test_large_shortlists_are_requested_by_job_family_and_date(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    job = cross_job.enqueue(lab.jobs, "2026-12-11")["jobId"]
    codes = [f"{i:06d}" for i in range(5000)]
    sessions = {f"2026-11-{i:02d}": dict(universe=5100, candidates=codes, ready=codes) for i in range(1, 28)}
    sessions["2026-12-09"] = dict(universe=5000, candidates=["000002"], ready=[], weights=None, control={})
    sessions["2026-12-08"] = dict(universe=5000, candidates=[], ready=[], weights={"000001": .2}, control={"000002": .25})
    selection = dict(mode="MARKET_DAILY", rule={"rankBy": "roe"}, sessions=sessions,
                     names={"000002": "样本乙", "000001": "样本甲"})
    study = dict(family="RESIDUAL", versions=[], selection=selection)
    with lab.db() as db:
        cross_job.save(db, job, {"studies": {"RESIDUAL": study}})
    [summary] = cross_job.reports(lab.jobs)
    assert len(json.dumps(summary)) < 2000
    assert summary["studies"][0]["selection"] == dict(mode="MARKET_DAILY", rule=selection["rule"],
                                                      days=sorted(sessions, reverse=True))
    app = FastAPI()
    app.include_router(lab.routes())
    client = TestClient(app)
    url = "/v1/paper/versions/desk-studies"
    payload = dict(mode="alphaSelection", version=1, researchJob=job, researchFamily="RESIDUAL", date="2026-12-09")
    assert client.post(url, json=payload).json() == dict(day=payload["date"], session=sessions[payload["date"]],
                                                         names={"000002": "样本乙"})
    assert client.post(url, json={**payload, "date": "2026-12-08"}).json()["names"] == selection["names"]
    assert client.post(url, json={**payload, "date": "2026-11-01"}).json()["session"]["candidates"] == codes
    for invalid in ({"researchJob": job + 1}, {"researchFamily": "QUALITY"}, {"date": "2026-12-10"}, {"date": None}):
        assert client.post(url, json={**payload, **invalid}).status_code == 422


@pytest.mark.parametrize("kind", ["dailyExecution", "execution"])
def test_desk_chart_uses_dated_lot_returns_and_keeps_orders_out_of_summary(tmp_path, kind):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    job = cross_job.enqueue(lab.jobs, "2026-12-11")["jobId"]
    sample = dict(strategy={"net": .02}, control={"net": -.03},
                  curve=[["2026-12-10", .999, 1], ["2026-12-11", 1.02, .97]],
                  indexCurve={"2026-12-11": 1.01}, orders=[{}], controlOrders=[{}])
    study = dict(family="QUALITY", versions=[], holdout={"net": .45}, development={"net": .6})
    study[kind] = dict(holdout=sample, development=dict(sample, strategy={"net": None}))
    with lab.db() as db:
        cross_job.save(db, job, {"studies": {"QUALITY": study}})
    report = cross_job.reports(lab.jobs)[0]["studies"][0][kind]
    assert report["holdout"]["returnSeries"] == [
        ["2026-12-10", -.001, 0, None], ["2026-12-11", .02, -.03, .01]]
    assert report["development"]["returnSeries"][-1][1] is None
    assert not {"curve", "indexCurve", "orders", "controlOrders"}.intersection(report["holdout"])


def test_long_desk_series_retains_both_endpoints():
    sample = dict(strategy={"net": .24}, control={"net": 0},
                  curve=[[str(i), 1 + i / 1000, 1] for i in range(241)])
    series = cross_job.return_series(sample)
    assert len(series) == 120
    assert series[0] == ["0", 0, 0, None]
    assert series[-1] == ["240", .24, 0, None]


def test_campaign_saves_exploration_and_opens_only_reviewed_arms(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    programs = [CrossProgram(family=family, name=family, hypothesis="一个可检验的假设",
                             falsifier="检验落后时证伪", originalMethod="阅读原文定义",
                             adaptation="对财务字段做适配", controlDescription="同股池和仓位",
                             cadence="WEEKLY", start=date(2026, 6, 1), holdoutDays=20,
                             code=f"# {family}\ndef decide(ctx): return {{}}") for family in BRIEFS]
    assert cross_job.enqueue(lab.jobs, "2026-12-03", programs) == cross_job.enqueue(lab.jobs, "2026-12-03", programs)
    monkeypatch.setattr(cross_job, "CrossPanel", lambda *_: object())
    monkeypatch.setattr(cross_job, "image_id", lambda: "sha256:" + "a"*64)
    monkeypatch.setattr(cross_job, "PythonStrategy", lambda *_: nullcontext())
    monkeypatch.setattr(cross_job.cross_screen, "evaluate", lambda *_args, **_kwargs: ({"net": .01}, {
        "net": -.02, "baseline": -.03, "distinctDecisions": 2, "sessionsWithTargets": 2,
    }))

    def invoke(schema, _):
        return schema(decisions=[dict(family=f, observe=f == "QUALITY", reason="同条件对照仍值得前向验证") for f in BRIEFS])

    ident = 1
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (ident,)).fetchone()[0])
    request.pop("strategyCapital")  # Saved campaigns created before flexible capital.
    cross_job.run(lab.jobs, ident, request, invoke, Program)
    [campaign] = cross_job.reports(lab.jobs)
    assert campaign["state"] == "DONE"
    assert len(campaign["studies"]) == 5
    assert [s["family"] for s in campaign["studies"] if s["versions"]] == ["QUALITY"]
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0


@pytest.mark.parametrize("use_daily", [False, True])
def test_alpha_campaign_freezes_program_before_holdout_and_opens_independent_pair(tmp_path, monkeypatch, use_daily):
    from datetime import timedelta
    from types import SimpleNamespace

    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    start = date(2026, 8, 3)
    days = [str(start + timedelta(days=i)) for i in range(32)]
    job = cross_job.enqueue_discovery(lab.jobs, days[-1], days[20])["jobId"]
    model = cross_job.ClockedProgram if use_daily else CrossProgram
    signals = {"labelClock": "WEEKLY"} if use_daily else {}
    candidate = model(family="RESIDUAL", name="行业残差", hypothesis="一个可检验的假设",
                             falsifier="检验落后时证伪", originalMethod="市场及行业回归",
                             adaptation="使用当日可见指标", controlDescription="同股池和仓位",
                             cadence="WEEKLY", start=start, holdoutDays=12, code="def decide(ctx): return {}", **signals)
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: (days[0], days[-1]))
    monkeypatch.setattr(cross_job, "ResearchPanel", lambda *_: SimpleNamespace(days=days))
    monkeypatch.setattr(cross_job, "ClockedPanel", lambda *_: SimpleNamespace(days=days))
    monkeypatch.setattr(cross_job, "image_id", lambda: "sha256:" + "a"*64)
    monkeypatch.setattr(cross_job, "PythonStrategy", lambda *_: nullcontext())
    monkeypatch.setattr(cross_job, "funding_inputs", lambda *_: {})
    monkeypatch.setattr(cross_job, "choose_funding", lambda *_: {"RESIDUAL": {"amount": 1000000}})
    monkeypatch.setattr(cross_job.cross_execution, "ArchivedTape", lambda *_: SimpleNamespace(warm=lambda *_: None, errors={}))
    monkeypatch.setattr(cross_job.cross_execution, "replay", lambda *_: {
        "strategy": {"fills": 2, "fees": 10}, "control": {"fills": 2, "fees": 15},
        "orders": [], "controlOrders": [], "curve": [], "indexCurve": {},
    })
    sample = dict(net=.01, baseline=.005, distinctDecisions=2, sessionsWithTargets=2, decisions={}, curve=[])
    monkeypatch.setattr(cross_job.cross_screen, "evaluate", lambda *_args, **_kwargs: (sample, sample))
    monkeypatch.setattr(cross_job.cross_daily_execution, "evaluate", lambda *_args, **_kwargs:
                        {p: cross_job.cross_execution.replay() for p in ("development", "holdout")})

    def investigate(_panel, phase, **options):
        assert options.get("aligned", False) is use_daily
        with lab.db() as db:
            archived = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (job,)).fetchone()[0])
        assert ("programs" in archived) == (phase[0] == days[20])
        return {"start": phase[0], "end": phase[-1]}

    def author(_invoke, first, holdout, evidence, prior):
        assert (first, holdout, evidence["end"], prior) == (days[0], 12, days[19], [])
        return candidate

    monkeypatch.setattr(cross_job.cross_alpha_evidence, "investigate", investigate)
    monkeypatch.setattr(cross_job, "author_discovery", author)
    monkeypatch.setattr(cross_job, "author_aligned", author)
    monkeypatch.setattr(cross_job, "review_batch",
                        lambda *_args, **_kwargs: {"RESIDUAL": SimpleNamespace(observe=True, reason="值得再研究", nextHypothesis="检验活跃市场与行业强度的相互关系")})
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (job,)).fetchone()[0])
    request["dailyApprox"] = use_daily
    cross_job.run(lab.jobs, job, request, None, Program)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == (2 if use_daily else 0)
        waiters = db.execute("SELECT request FROM paper_job WHERE state='QUEUED' AND json_type(request,'$.parentDiscovery')='integer'").fetchall()
        assert len(waiters) == int(use_daily)
        if use_daily:
            child = json.loads(waiters[0][0])
            assert child["parentDiscovery"] == job
            assert child["holdoutAfter"] >= days[-1]
            assert child["minimumSessions"] == 20
    assert cross_job.observe_discovery(lab.jobs, job, Program) == cross_job.observe_discovery(lab.jobs, job, Program)
    with lab.db() as db:
        assert [tuple(row) for row in db.execute("""
            SELECT json_extract(spec,'$.rule.crossSignalSet'),json_extract(spec,'$.rule.crossControl')
            FROM paper_version ORDER BY id""")] == [(f"ALPHA_V{2 if use_daily else 1}", control) for control in (0, 1)]
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0


def test_waiting_cross_study_does_not_block_daily_queue(tmp_path):
    from datetime import datetime

    from finscope_market_data.paper import daily_python
    from finscope_market_data.paper.engine import SHANGHAI

    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("INSERT INTO paper_job(id,state,request,created) VALUES(27,'WAITING_DATA',?,?)",
                   (json.dumps(dict(crossSection=True)), "2026-12-04"))
    now = datetime(2026, 12, 4, 20, 10, tzinfo=SHANGHAI)
    scheduled = daily_python.queue(lab.jobs, now)
    assert scheduled["jobId"] != 27
    assert scheduled == daily_python.queue(lab.jobs, now)
