import json
from datetime import datetime

import pytest

from finscope_market_data.paper import cross_job, cross_protocol, daily_python
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.research import Program

CUTOFF = "2026-12-10T15:00:00+08:00"
CHILD = "def decide(ctx): return None if revision_check('*', ctx['cash'] <= 0) else {}"


def fixture(lab, *, published=True):
    program = dict(name="行业相对质量", family="QUALITY", hypothesis="行业内质量分组", falsifier="费用后落后对照",
                   originalMethod="行业内质量分组", adaptation="经营现金收益率", controlDescription="使用同一组候选",
                   cadence="DAILY", start="2026-08-03", holdoutDays=12, code="def decide(ctx): return {}",
                   screen=dict(filters=[], count=10, rankBy="roe", descending=True))
    request = dict(dynamicUniverse=True, crossSection=True, researchDate="2026-12-08", capital=200000,
                   programs=[program], direction=dict(pool="MARKET_DAILY"), researchOnly=not published)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("INSERT INTO paper_job(id,state,request,created) VALUES(1,'DONE',?,'2026-12-08')", (json.dumps(request),))
        versions = []
        if published:
            for version in (1, 2):
                control = version == 2
                versions.append(dict(id=version, control=control))
                spec = dict(capital=200000, rule=dict(name="原策略", code=program["code"], crossControl=control,
                                                       crossUniverseMode="MARKET_DAILY"))
                db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}','2026-12-08')",
                           (version, f"cross-section:1:{version}", json.dumps(spec)))
                db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,'2026-12-08','{}','RUNNING')", (version,))
                for day in ("09", "11"):
                    at = f"2026-12-{day}T15:00:00+08:00"
                    db.execute("INSERT INTO paper_point VALUES(?,?,?)",
                               (version, at, json.dumps(dict(at=at, equity=200100, events=[dict(action="成交", fee=5)]))))
        row = dict(name=program["name"], hypothesis=program["hypothesis"], selection=dict(mode="MARKET_DAILY"),
                   holdout=dict(end="2026-12-08"), review="换手过高", versions=versions)
        cross_job.save(db, 1, dict(studies=dict(QUALITY=row)))


def prepare(lab, monkeypatch, version=1, pool="MARKET_DAILY"):
    monkeypatch.setattr(daily_python, "pools", lambda *_: {})
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: ("2026-03-02", "2026-12-09"))

    def invoke(schema, prompt):
        assert "行业内质量分组" in prompt and "换手过高" not in prompt
        return schema(mechanism="资金行为", sourceId="qlib" if version else "dynamic-study-1", pool=pool,
                      hypothesis="延长持有期能减少换手和成本", falsifier="扣费后持续落后同池对照",
                      comparison="相同条件只调整持有期", baseVersion=version, funding=dict(capital=None, reason="默认本金"))
    return daily_python.prepare(lab.jobs, dict(researchDate="2026-12-10", researchCutoff=CUTOFF), invoke)


def author(request, *, changed):
    def invoke(schema, prompt):
        original = request["dynamicParent"]["program"]
        assert original["code"] in prompt and "换手过高" not in prompt and "positionDetails" in prompt
        assert "-22000" not in prompt
        assert (cross_protocol.TIMING_INPUTS in prompt) == bool(request.get("dailyTiming"))
        assert (cross_protocol.QUALITY_INPUTS in prompt) == bool(request.get("dailyQuality"))
        for name, instructions in cross_protocol.CYCLE_INPUTS.items():
            assert (instructions in prompt) == (request.get("dailyCycle") == name)
        code = CHILD if changed else "# 仅改注释\n" + original["code"]
        return schema(**{**original, "code": code, "screen": dict(original["screen"], factors=[], industryRelative=False)})
    return cross_protocol.author_dynamic(invoke, request, "2026-08-03", 12)


def test_dynamic_parent_uses_only_known_main_account_and_publishes_independent_pair(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab)
    with lab.db() as db:
        assert daily_python.dynamic_revisions(db, datetime.fromisoformat("2026-12-08T15:00")) == ({}, {})
    for version, mode in [(2, "MARKET_DAILY"), (1, "MARKET_MINUTE")]:
        with pytest.raises(ValueError, match="同池"):
            prepare(lab, monkeypatch, version, mode)
    request = prepare(lab, monkeypatch)
    assert request["capital"] == request["funding"]["amount"] == 200000
    assert request["dynamicParent"]["forward"][0]["fees"] == 5
    assert request["dynamicParent"]["forward"][0]["through"] < CUTOFF
    with pytest.raises(ValueError, match="实际规则"):
        author(request, changed=False)
    child = author(request, changed=True)
    with lab.db() as db:
        row = dict(funding=request["funding"], selection=dict(mode="MARKET_DAILY"),
                   portfolioAware=True, revisionOf=dict(job=1, version=1))
        pair = cross_job.publish(lab.jobs, db, 3, child, "sha256:" + "a"*64, row, Program, paired=True)
        assert [v["id"] for v in pair] == [3, 4]
        for i in (3, 4):
            spec = lab.spec(db, i)
            assert spec.parent == 1 and spec.rule.crossPortfolioAware and spec.rule.crossTargetExecution
            assert spec.rule.crossControl == (i == 4)
            book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (i,)).fetchone()[0])
            assert book["cash"] == 200000 and "control" not in book and not book["positions"]
        assert db.execute("SELECT book FROM paper_account WHERE id=1").fetchone()[0] == "{}"
        assert db.execute("SELECT count(*) FROM paper_point WHERE id>2").fetchone()[0] == 0


def test_unpublished_study_can_be_revised_without_unlocking_paper_accounts(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab, published=False)
    request = prepare(lab, monkeypatch, 0)
    assert request["dynamicParent"]["job"] == 1 and request["researchOnly"]
    assert author(request, changed=True).screen.count == 10


def managed_fixture(lab, published):
    fixture(lab, published=published)
    with lab.db() as db:
        db.execute("""UPDATE paper_job SET request=json_set(request,'$.researchOnly',0)""")
        data = json.loads(db.execute("SELECT result FROM paper_walk_result").fetchone()[0])
        row = data["studies"]["QUALITY"]
        row.update(portfolioAware=True, dailyExecution=dict(
            holdout=dict(strategy=dict(net=-.10), control=dict(net=.01),
                         contributions=dict(net=-22000, stocks=[dict(code="A", net=-22000)]))
        ))
        for account in row["versions"]:
            account.update(capital=200000)
        cross_job.save(db, 1, data)
        if published:
            for version in (1, 2):
                at = CUTOFF
                point = dict(at=at, equity=199995 if version == 1 else 200000, holdings={}, positionValues={},
                             receivable=0, events=[dict(action="未成交", reason="不足一手")])
                db.execute("DELETE FROM paper_point WHERE at<? AND id=?", (at, version))
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (version, at, json.dumps(point)))


@pytest.mark.parametrize("published,trigger", [(True, "FORWARD"), (False, "HISTORY")])
def test_evening_revision_pins_original_and_only_schedules_once(tmp_path, monkeypatch, published, trigger):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    managed_fixture(lab, published)
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: ("2026-03-02", "2026-12-10"))
    now = datetime.fromisoformat(CUTOFF).replace(hour=20)
    daily = daily_python.queue(lab.jobs, now)
    with lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE' WHERE id=?", (daily["jobId"],))
    child = daily_python.queue(lab.jobs, now)
    assert child != daily and child == daily_python.queue(lab.jobs, now)
    with lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE' WHERE id=?", (child["jobId"],))
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (child["jobId"],)).fetchone()[0])
        assert daily_python.revision_candidate(db, now) is None
    assert daily_python.queue(lab.jobs, now) == child
    assert request["revisionTrigger"]["kind"] == trigger
    assert request["researchCutoff"] == CUTOFF
    assert request["capital"] == 200000 and not request["researchOnly"]

    def invoke(schema, prompt):
        assert "-22000" not in prompt and "换手过高" not in prompt
        if published:
            assert "不足一手" in prompt
        return schema(mechanism="资金行为", hypothesis="延长持有以减少调仓成本", falsifier="费用上升且回撤扩大时放弃",
                      comparison="与原主策略比较换手和扣费收益")
    ready = daily_python.prepare(lab.jobs, request, invoke)
    assert ready["direction"]["baseVersion"] == int(published)
    candidate = author(ready, changed=True)
    assert candidate.controlDescription.startswith("研究 #1 原主策略")
    with lab.db() as db:
        original = request["dynamicParent"]["program"]
        pair = cross_job.publish(lab.jobs, db, 4, candidate, "sha256:" + "b"*64,
                                 dict(funding=ready["funding"], selection=dict(mode="MARKET_DAILY"), portfolioAware=True),
                                 Program, paired=True, original=original)
        main, control = (lab.spec(db, v["id"]).rule for v in pair)
        assert not main.crossControl and main.code == candidate.code
        assert control.crossControl and control.crossParentControl and control.code == original["code"]


def test_pending_data_or_unsettled_trades_cannot_drive_an_automatic_revision(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    managed_fixture(lab, True)
    cutoff = datetime.fromisoformat(CUTOFF)
    with lab.db() as db:
        assert daily_python.revision_candidate(db, cutoff.replace(hour=14)) is None
        db.execute("UPDATE paper_job SET request=json_set(request,'$.revisionTrigger',json_object('kind','HISTORY'))")
        assert daily_python.revision_candidate(db, cutoff) is None


def test_parent_feedback_keeps_first_fill_cost_and_pre_window_valuation(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab)
    end = datetime.fromisoformat(CUTOFF)
    with lab.db() as db:
        db.execute("DELETE FROM paper_point WHERE id=1")
        at = "2026-12-09T09:35:00+08:00"
        buy = dict(code="600001", side="BUY", quantityRequested=200, quantity=100, fee=5., price=10.,
                   action="成交", fillStatus="PARTIAL", internal="not a feedback field")
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (at, json.dumps(dict(at=at, equity=199995, events=[buy]))))
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (CUTOFF, json.dumps(dict(
            at=CUTOFF, equity=199995, events=[dict(code="600001", action="未成交", reason="行情缺失")]))))
        [row] = daily_python.feedback(db, end, version_id=1)
        assert row["netChange"] == -0.000025
        assert row["recentOrders"][0]["fillStatus"] == "PARTIAL" and "internal" not in row["recentOrders"][0]
        assert row["recentOrders"][1]["reason"] == "行情缺失"
        before = "2026-11-30T15:00:00+08:00"
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (before, json.dumps(dict(at=before, equity=199990))))
        [row] = daily_python.feedback(db, end, version_id=1)
        assert row["priorAt"] == before and row["netChange"] == .000025
        assert all("recentOrders" not in entry for entry in daily_python.feedback(db, end))


def leading_fixture(lab):
    managed_fixture(lab, False)
    with lab.db() as db:
        db.execute("UPDATE paper_job SET request=json_set(request,'$.portfolioAware',1)")
        data = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=1").fetchone()[0])
        study = data["studies"]["QUALITY"]
        study["dailyExecution"] = {k: dict(strategy=dict(net=.08, fills=4, staleMarks=0),
                                         control=dict(net=.04, fills=3, staleMarks=0))
                                   for k in ("development", "holdout")}
        cross_job.save(db, 1, data)


def test_leader_plan_is_daily_idempotent_independent_and_does_not_repeat_code(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    leading_fixture(lab)
    monkeypatch.setattr(cross_job, "observed_window", lambda _, day: ("2026-03-02", day))
    previous = []
    axes = ("ENTRY", "EXIT", "SELECTION", "CASH_QUALITY", "PEER_TREND", "DURATION",
            "DURABLE", "REENTRY", "BUDGET", "FAIR_GROWTH", "MARGINAL", "CONCENTRATION", None)
    for day, axis in zip(("10", "11", "14", "15", "16", "17", "18", "21", "22", "23", "24", "25", "28"), axes):
        at = datetime.fromisoformat(f"2026-12-{day}T20:01:00+08:00")
        regular = daily_python.queue(lab.jobs, at)
        with lab.db() as db:
            db.execute("UPDATE paper_job SET state='DONE' WHERE id=?", (regular["jobId"],))
        job = daily_python.queue(lab.jobs, at)
        if axis is None:
            assert job == regular
            break
        assert job != regular and daily_python.queue(lab.jobs, at) == job
        with lab.db() as db:
            raw = db.execute("SELECT request FROM paper_job WHERE id=?", (job["jobId"],)).fetchone()[0]
            request = json.loads(raw)
            assert request["dynamicParent"]["job"] == 1 and request["researchOnly"] and not request["autoStart"]
            assert request["revisionTrigger"]["axis"] == axis and request["revisionTrigger"]["kind"] == "LEADER"
            assert request["dailyTiming"] is True
            use_quality = axis in ("CASH_QUALITY", "PEER_TREND")
            assert bool(request.get("dailyQuality")) == use_quality
            assert request.get("dailyCycle") == (axis if axis in ("DURABLE", "REENTRY", "FAIR_GROWTH") else None)
            assert [r["job"] for r in request["priorRevisions"]] == previous[::-1]

            def invoke(schema, prompt):
                assert daily_python.LEADER_AXES[axis][1] in prompt
                assert (cross_protocol.QUALITY_INPUTS in prompt) == use_quality
                for name, instructions in cross_protocol.CYCLE_INPUTS.items():
                    assert (instructions in prompt) == (name == axis)
                assert cross_protocol.TIMING_INPUTS in prompt and "volatility20" in prompt and "rebound" in prompt
                return schema(mechanism="行为偏差", hypothesis="反弹形成之后再入场可减少亏损", falsifier="若组合回撤扩大则放弃",
                              comparison="与原主策略比较最大回撤和收益")
            ready = daily_python.prepare(lab.jobs, request, invoke)
            if previous:
                with pytest.raises(ValueError, match="不能重复"):
                    author(ready, changed=True)
            else:
                assert author(ready, changed=True).code == CHILD
            request["programs"] = [{"name": axis, "code": "# old\n" + CHILD}]
            db.execute("UPDATE paper_job SET created=?,state='DONE',request=? WHERE id=?",
                       (at.isoformat(), json.dumps(request), job["jobId"]))
            previous.append(job["jobId"])
        assert daily_python.queue(lab.jobs, at) == job
    assert len(set(previous)) == 12


@pytest.mark.parametrize("pool,cadence", [("MARKET_MINUTE", "DAILY"), ("MARKET_DAILY", "WEEKLY")])
def test_extra_leader_directions_only_run_on_daily_close_studies(tmp_path, pool, cadence):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    leading_fixture(lab)
    with lab.db() as db:
        data = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=1").fetchone()[0])
        data["studies"]["QUALITY"]["selection"]["mode"] = pool
        cross_job.save(db, 1, data)
        db.execute("UPDATE paper_job SET request=json_set(request,'$.direction.pool',?,'$.programs[0].cadence',?)",
                   (pool, cadence))
        cutoff = datetime.fromisoformat(CUTOFF)
        for axis in ("ENTRY", "EXIT", "SELECTION"):
            assert daily_python.leader_candidate(db, cutoff)[1] == axis
            req = dict(revisionTrigger=dict(kind="LEADER", axis=axis), dynamicParent=dict(job=1))
            db.execute("INSERT INTO paper_job(state,request,created) VALUES('DONE',?,'2026-12-09')",
                       (json.dumps(req),))
        assert daily_python.leader_candidate(db, cutoff) is None


@pytest.mark.parametrize("phase,leg,change", [
    ("development", "strategy", {"net": -.01}), ("holdout", "control", {"net": .08}),
    ("development", "control", {"fills": 0}), ("holdout", "strategy", {"staleMarks": 1}),
    ("holdout", "strategy", {"net": None}),
])
def test_leader_requires_paired_filled_fresh_outperformance_in_both_windows(tmp_path, phase, leg, change):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    leading_fixture(lab)
    with lab.db() as db:
        cutoff = datetime.fromisoformat(CUTOFF)
        assert daily_python.leader_candidate(db, cutoff)[1] == "ENTRY"
        data = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=1").fetchone()[0])
        data["studies"]["QUALITY"]["dailyExecution"][phase][leg].update(change)
        cross_job.save(db, 1, data)
        assert daily_python.leader_candidate(db, cutoff) is None
