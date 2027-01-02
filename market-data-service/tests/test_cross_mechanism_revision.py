from copy import deepcopy
from datetime import datetime, timedelta
import json

import pytest

from finscope_market_data.paper import cross_candidate_study, cross_job, cross_mechanism_study, cross_mechanisms
from finscope_market_data.paper import cross_protocol, cross_revision, cross_revision_evidence, daily_python
from finscope_market_data.paper.lab import PaperLab

NOW = datetime.fromisoformat("2026-12-14T20:55:00+08:00")


def test_data_gaps_resume_only_frozen_revision_on_later_session_and_stop(tmp_path, monkeypatch):
    from finscope_market_data.paper import research

    class Clock:
        @staticmethod
        def now(zone):
            return now

    monkeypatch.setattr(research, "datetime", Clock)
    jobs = PaperLab(tmp_path / "paper.db", None).jobs
    now = NOW.replace(day=18)
    request = dict(programs=[{"code": "frozen"}], mechanismRevision={"digest": "parent"})
    job = jobs.submit(request, "daily-mechanism-revision:2026-12-18")["jobId"]
    gaps = {"holdout": {"openingGaps": {"600000": ["2026-12-10"]}, "unresolved": []}}
    error = cross_revision.IncompleteRevision(gaps)
    for day in (18, 21, 22):
        now = NOW.replace(day=day)
        jobs.update(job, "DEVELOPMENT", "replay")
        assert cross_revision.defer_missing_data(jobs, job, request, error, now)
        assert not cross_revision.defer_missing_data(jobs, job, request, error, now)
        assert jobs.poll_queue(True) is None
        if day == 18:
            now = NOW.replace(day=19)
            assert jobs.poll_queue(False) is None
        now = NOW.replace(day=max(day + 1, 21), hour=16)
        assert jobs.poll_queue(False) is None
        now = now.replace(hour=20)
        row = jobs.poll_queue(False)
        if day == 22:
            assert row is None
        else:
            request = json.loads(row["request"])
            assert request["programs"] == [{"code": "frozen"}] and request["dataGaps"] == gaps
    with jobs.lab.db() as db:
        state, log = db.execute("SELECT state,log FROM paper_job").fetchone()
        assert state == "FAILED" and "补查次数已用完" in json.loads(log)[-1]


def archive(lab, key="contracts"):
    program = cross_mechanisms.programs()[key]
    terms = dict(amount=10000, reason="保留原研究本金")
    request = cross_candidate_study.research_request(program, key, "2026-12-11", terms)
    report = dict(trades=[], closed=0, openNet=0., unallocated=0., recent=[], worst=[])
    metrics = dict(fills=4, fees=21., net=.01, meanExposure=.2, maximumDrawdown=.05, staleMarks=0, missingRaw=0, unresolvedActionDays=0)
    sample = dict(start="2026-09-28", end="2026-11-13", days=30, strategy=metrics, control=metrics,
                  tradeReview=report, controlReview=report, orders=[], controlOrders=[], unresolved=[], actionErrors={},
                  openingGaps={}, curve=[["2026-09-28", 1., 1.]], indexCurve={"2026-09-28": 1.}, benchmark=.005)
    study = dict(family=program.family, validation=dict(mechanism=key), versions=[], funding=terms,
                 selection=dict(mode="MARKET_DAILY", sessions={"2026-09-28": dict(candidates=["000001"],
                                weights={"000001": .3}, control={"000001": .3}, contracts={"events": []})}),
                 execution=dict(method=cross_mechanism_study.METHOD, development=sample,
                                holdout=dict(sample, end="2026-12-11", private="留出段不可见")))
    result = dict(studies={program.family: study}, asOf="2026-12-11", image="pinned")
    with lab.db() as db:
        lab.jobs.schema(db)
        job = db.execute("INSERT INTO paper_job(state,request,created,auto_key) VALUES('DONE',?,?,?)",
                         (json.dumps(request), "2026-12-14T20:30:00+08:00", "daily-candidate:" + key)).lastrowid
        cross_job.save(db, job, result)
    return job, study


def test_nightly_revision_is_unique_locks_original_and_sends_no_holdout(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "lab.db", None)
    job, _ = archive(lab)
    monkeypatch.setattr(daily_python, "queue_revision", lambda *a, **k: None)
    regular = daily_python.queue(lab.jobs, NOW)["jobId"]
    with lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE' WHERE id=?", (regular,))
    result = daily_python.queue(lab.jobs, NOW)
    assert result != {"jobId": regular} and daily_python.queue(lab.jobs, NOW) == result
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (result["jobId"],)).fetchone()[0])
        # Keep the new revision inside the simulated interval even when the host date is later.
        db.execute("UPDATE paper_job SET state='DONE',created=? WHERE id=?", (NOW.isoformat(), result["jobId"]))
    assert cross_revision.queue(lab.jobs, NOW) == result
    assert cross_revision.queue(lab.jobs, NOW + timedelta(days=1)) is None
    assert request["revisionTrigger"] == dict(job=job, kind="DEVELOPMENT", through="2026-11-13")
    assert request["researchDate"] == "2026-12-11" and request["mechanismRevision"]["mechanism"] == "contracts"
    parent = request["dynamicParent"]["program"]

    def author(model, message):
        assert "留出段不可见" not in message and "onlyControl" in message and "order_event" in message
        if model is daily_python.RevisionIdea:
            return model(mechanism="信息优势", hypothesis="修正首日冲高的入场判断", falsifier="若收益不及原版则拒绝",
                         comparison="仅在下单时调整原来的价格确认")
        assert model is cross_protocol.AuthoredRevision and "observations" in message
        return model.model_validate(dict(parent, code="def decide(ctx): return {}", cadence="MONTHLY",
                                         evidenceNumber=1, primaryMetric="NET", counterexample="冲高后继续上涨可能踏空",
                                         screen=dict(parent["screen"], count=1)))

    prepared = daily_python.prepare_revision(request, author)
    program = cross_protocol.author_dynamic(author, prepared, parent["start"], parent["holdoutDays"])
    assert prepared["revisionPlan"]["basis"]["job"] == job
    assert prepared["revisionPlan"]["comparator"] == "PARENT" and "primaryMetric" not in program.model_dump()
    assert program.screen.count == parent["screen"]["count"] and program.cadence == "DAILY"
    assert prepared["fillRaw"]
    cross_revision.verify_parent(lab.jobs, prepared, "pinned", program)
    with pytest.raises(ValueError, match="执行环境"):
        cross_revision.verify_parent(lab.jobs, prepared, "changed", program)
    with pytest.raises(ValueError, match="本金"):
        cross_revision.verify_parent(lab.jobs, dict(prepared, capital=20000), "pinned", program)
    with lab.db() as db:
        db.execute("UPDATE paper_walk_result SET result=json_set(result,'$.image','other') WHERE job=?", (job,))
    with pytest.raises(ValueError, match="档案"):
        cross_revision.verify_parent(lab.jobs, prepared, "pinned", program)


@pytest.mark.parametrize("change", ["unresolved", "cash", "orders", "selection", "evidence", "weights"])
def test_revision_requires_identical_dated_inputs_control_and_healthy_tape(tmp_path, change):
    _, parent = archive(PaperLab(tmp_path / "lab.db", None))
    child = deepcopy(parent)
    cross_revision.verify_comparison(parent, child)
    e = child["execution"]["holdout"]
    row = child["selection"]["sessions"]["2026-09-28"]
    if change == "cash":
        e["curve"][0][2] = 1.001
    elif change == "orders":
        e["controlOrders"].append(dict(code="600001"))
    elif change == "evidence":
        row["contracts"]["events"].append(dict(id="newly-added"))
    elif change == "selection":
        row["candidates"].clear()
    elif change == "weights":
        row["control"] = {}
    else:
        e["unresolved"].append("2026-12-01/600001")
    with pytest.raises(ValueError):
        cross_revision.verify_comparison(parent, child)


def test_distinct_revision_errors_and_both_phases_archived_without_performance(tmp_path):
    from finscope_market_data.paper.cross_revision_replay import archive_gaps

    job, parent = archive(PaperLab(tmp_path / "lab.db", None))
    child = deepcopy(parent)
    day = "2026-09-28"
    session = child["selection"]["sessions"][day]
    session["flowCoverage"] = {}
    with pytest.raises(ValueError, match="时点证据.*flowCoverage"):
        cross_revision.verify_comparison(parent, child)
    del session["flowCoverage"]
    session["control"] = {}
    with pytest.raises(ValueError, match="原主策略目标权重"):
        cross_revision.verify_comparison(parent, child)
    session["control"] = session["weights"]
    child["execution"]["development"]["openingGaps"] = {"600000": [day]}
    child["execution"]["holdout"]["unresolved"] = ["2026-12-01/600001"]
    with pytest.raises(cross_revision.IncompleteRevision, match="开盘缺 1 个证券日") as failed:
        cross_revision.verify_comparison(parent, child)
    request = {"replayOf": 67, "dynamicParent": {"job": job}, "mechanismRevision": {"digest": "parent"},
               "failedDigest": "child", "researchDate": "2026-12-11"}
    report = json.loads(archive_gaps(tmp_path, request, failed.value.gaps).read_text())
    assert report["gaps"]["holdout"]["unresolved"] == ["2026-12-01/600001"]
    assert report["gaps"]["development"]["openingGaps"] == {"600000": [day]}
    assert "net" not in report["gaps"]["holdout"]["strategy"]


def test_forward_includes_separate_settled_cash_and_control_only_losses_excludes_future(tmp_path):
    lab = PaperLab(tmp_path / "lab.db", None)
    versions = [dict(id=i, control=i == 2, capital=10000) for i in (2, 1)]
    cutoff = datetime.fromisoformat("2026-12-02T15:00:00+08:00")
    with lab.db() as db:
        for i, code in ((1, "A"), (2, "B")):
            db.execute("INSERT INTO paper_version VALUES(?,?,?,?,'2026-11-30')", (i, str(i), "{}", "{}"))
            db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,'2026-11-30','{}','RUNNING')", (i,))
            for d in (1, 2, 3):
                dt = f"2026-12-{d:02}T15:00:00+08:00"
                holdings = {code: 100} if d == 1 else {}
                point = dict(at=dt, equity=9995 if d == 1 else 10190 if i == 1 else 9890, holdings=holdings,
                             positionValues={code: 1000} if holdings else {}, receivable=0.,
                             events=[dict(code=code, side="BUY" if d == 1 else "SELL", action="成交", fee=5.,
                                          quantity=100, price=10 if d == 1 else 12 if i == 1 else 9)])
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, dt, json.dumps(point)))
        result = cross_revision_evidence.forward(db, versions, cutoff)
        assert result["days"] == 2 and result["onlyControl"]["net"] == -110
        assert result["strategy"]["fees"] == 10 and result["control"]["maximumDrawdown"] == pytest.approx(.011)
        assert result["onlyControl"]["examples"][0]["code"] == "B"
        assert result["pnlAttribution"]["difference"]["exit"] == 300
        assert result["pnlAttribution"]["difference"]["cost"] == 0
        assert "2026-12-03" not in json.dumps(result)
        db.execute("UPDATE paper_point SET point=json_set(point,'$.stale',json('[1]')) WHERE id=2 AND at=?",
                   (cutoff.isoformat(),))
        assert cross_revision_evidence.forward(db, versions, cutoff) is None
        db.execute("DELETE FROM paper_point WHERE id=2 AND at=?", (cutoff.isoformat(),))
        assert cross_revision_evidence.forward(db, versions, cutoff) is None


def test_repeated_forward_study_needs_new_sessions_and_a_new_event():
    previous = dict(days=3, end="2026-12-03")
    current = dict(days=8, strategy=dict(recentOrders=[dict(at="2026-12-03T09:35:00")]), control=dict(recentOrders=[]))
    assert not cross_revision.new_settlements(current, previous)
    current["control"]["recentOrders"].append(dict(at="2026-12-04T09:35:00"))
    assert not cross_revision.new_settlements(dict(current, days=7), previous)
    assert cross_revision.new_settlements(current, previous)


def test_order_comparison_preserves_partial_rejected_and_absent_fills_without_pairing_other_symbols():
    from finscope_market_data.paper.cross_trial_report import order_differences

    sale = dict(code="600001", at="2026-11-13T09:30:00+08:00", side="SELL", quantityRequested=200,
                quantity=100, price=10., fee=5., action="成交", fillStatus="PARTIAL")
    buy = dict(sale, side="BUY", quantity=200, fillStatus="FILLED")
    rejected = dict(sale, code="600002", action="未成交", fillStatus="UNFILLED", reason="停牌")
    same = dict(sale, code="600003")
    diff = order_differences(dict(orders=[same, buy, rejected], controlOrders=[sale, same]))
    assert [(x["code"], x["side"]) for x in diff] == [("600001", "BUY"), ("600001", "SELL"), ("600002", "SELL")]
    assert not diff[0]["control"] and not diff[1]["strategy"]
    assert diff[1]["control"][0]["quantity"] == 100 and diff[1]["control"][0]["quantityRequested"] == 200
    assert diff[2]["strategy"][0]["reason"] == "停牌" and "price" not in diff[2]["strategy"][0]
    assert order_differences(dict(orders=[sale, buy], controlOrders=[buy, sale])) == []


def test_reductions_reconcile_prior_target_and_real_holdings_without_assuming_an_exit():
    path = [["2026-11-06", 7.9, 200], ["2026-11-09", 18., 100], ["2026-11-10", 24., 0]]
    fill = dict(code="600001", at=path[1][0] + "T09:30:00", side="SELL", action="成交", quantity=100,
                executionOpen=11., price=10.99, fee=5.55)
    report = dict(trades=[dict(code=fill["code"], path=path)])
    sample = dict(controlReview=report, controlOrders=[fill, dict(fill, at=path[2][0]), dict(fill, quantity=50)])
    rows = cross_revision_evidence.partial_sales(sample, {path[0][0]: {"control": {"600001": .215}}}, control=True)
    assert len(rows) == 1
    assert rows[0]["before"] == 200 and rows[0]["after"] == 100 and rows[0]["target"] == .215
    assert rows[0]["opening"] == 11. and rows[0]["fee"] == 5.55


def test_later_iterations_get_prior_development_failures_but_not_holdout_or_future_children(tmp_path):
    lab = PaperLab(tmp_path / "test.db", None)
    parent, study = archive(lab)
    study.update(name="调整仓位", adaptation="只改变小幅调整")
    study["validation"]["revision"] = dict(comparison=dict(development={"changed": 0}, holdout={"private": True}))
    study["review"] = "留出段评议"
    with lab.db() as db:
        for day in ("2026-12-14", "2026-12-15"):
            child = db.execute("INSERT INTO paper_job(state,request,created,auto_key) VALUES('DONE',?,?,?)",
                               (json.dumps(dict(dynamicParent=dict(job=parent))), day,
                                "daily-mechanism-revision:" + day)).lastrowid
            cross_job.save(db, child, dict(studies={study["family"]: study}))
        _, attempts = cross_revision.previous(db, parent, NOW)
    assert attempts == [dict(job=parent + 1, name=study["name"], adaptation=study["adaptation"],
                             differences={"changed": 0}, sameOrders=True)]


def test_opening_study_reconciles_actual_fees_with_net_and_counts_only_fills():
    from finscope_market_data.paper.cross_opening_study import effects

    fill = dict(action="成交", quantity=100, price=12.3456)
    sample = dict(strategy=dict(net=.002, fees=5.5, meanExposure=.42, maximumDrawdown=.04, fills=1),
                  control=dict(net=.004, fees=11., meanExposure=.40, maximumDrawdown=.03, fills=2),
                  orders=[fill, dict(action="未成交")], controlOrders=[fill, fill],
                  contributions=dict(net=-20., feeEffect=5.5, residual=0.),
                  lotDecisions=[[dict(retained=True), dict(retained=False)], []], tradeReview={}, controlReview={})
    result = effects(sample, 10000)
    assert result["saved"] == 5.5 and result["net"] == -20 and result["other"] == -25.5
    assert result["retained"] == 1 and result["reviewed"] == 2
    assert result["turnover"] == -1234.56 and result["fills"] == -1
    assert result["drawdown"] == pytest.approx(.01) and result["exposure"] == pytest.approx(.02)
    sample["contributions"]["feeEffect"] = 0.
    with pytest.raises(ValueError, match="核平"):
        effects(sample, 10000)


def test_opening_study_registers_once_without_enrolling_and_reports_only_selected_phase(tmp_path):
    from finscope_market_data.paper import cross_lot_retention, cross_opening_study, cross_trial_report

    lab = PaperLab(tmp_path / "lab.db", None)
    parent, _ = archive(lab)
    with lab.db() as db:
        request, study, lock = cross_revision.parent_record(db, parent)
    spec = dict(job=parent, rule=cross_lot_retention.RULE, digest=lock["digest"])
    request.update(researchOnly=True, openingStudy=spec)
    study["validation"]["openingStudy"] = spec
    study.update(adaptation="保留股数", controlDescription="原版开盘分配")
    study["selection"]["names"] = {"000001": "甲"}
    for phase in cross_revision.PHASES:
        sample = study["execution"][phase]
        sample["contributions"] = dict(stocks=[dict(code="000001", net=-2.)])
    study["execution"]["development"]["lotDecisions"] = [[dict(code="000001", retained=True)], []]
    result = dict(studies={study["family"]: study}, asOf="2026-12-11", image="pinned")
    with pytest.raises(ValueError, match="冻结源码"):
        cross_opening_study.register(lab, dict(request, capital=9000), result)
    job = cross_opening_study.register(lab, request, result)
    assert cross_opening_study.register(lab, request, result) == job
    dev = cross_trial_report.report(lab, job, "development", "minute")
    assert dev["lotDecisions"][0]["retained"] and dev["differences"] == []
    assert dev["stockEffects"] == [{"code": "000001", "net": -2.}] and dev["names"] == {"000001": "甲"}
    assert [r["label"] for r in dev["rows"]] == ["保留整手", f"原主策略 #{parent}"]
    assert not cross_trial_report.report(lab, job, "holdout", "minute")["lotDecisions"]
    with lab.db() as db:
        assert cross_revision.parent_record(db, job) is None
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 0
        db.execute("UPDATE paper_job SET request=json_set(request,'$.origin','变化') WHERE id=?", (parent,))
    with pytest.raises(ValueError, match="发生变化"):
        cross_opening_study.register(lab, request, result)


def test_history_only_retry_preserves_failure_and_never_creates_a_book(tmp_path):
    from finscope_market_data.paper import cross_revision_replay

    lab = PaperLab(tmp_path / "lab.db", None)
    parent, study = archive(lab)
    with lab.db() as db:
        req, _, lock = cross_revision.parent_record(db, parent)
        req.update(mechanismRevision=lock, dynamicParent={"job": parent})
        failed = db.execute("""INSERT INTO paper_job(state,request,created,auto_key,log)
            VALUES ('FAILED',?,?,?,'["初筛不同"]')""",
            (json.dumps(req), NOW.isoformat(), "daily-mechanism-revision:2026-12-14")).lastrowid
        request = cross_revision_replay.source(db, failed)
        with pytest.raises(ValueError, match="失败"):
            cross_revision_replay.source(db, parent)
    assert request["researchOnly"] and not request["autoStart"] and not request["fillRaw"]
    study.update(versions=[], review="仅历史")
    result = {"image": "pinned", "asOf": request["researchDate"], "studies": {req["programs"][0]["family"]: study}}
    registered = cross_revision_replay.register(lab, request, result)
    assert registered != failed and registered == cross_revision_replay.register(lab, request, result)
    with lab.db() as db:
        assert tuple(db.execute("SELECT state,log FROM paper_job WHERE id=?", (failed,)).fetchone()) == (
            "FAILED", '["初筛不同"]')
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM paper_walk_result").fetchone()[0] == 2
    with pytest.raises(ValueError, match="原任务"):
        cross_revision_replay.register(lab, {**request, "autoStart": True}, result)
    with pytest.raises(ValueError, match="原研究"):
        cross_revision_replay.register(lab, request, {**result, "image": "modified"})
    study["versions"] = [{"id": 5}]
    with pytest.raises(ValueError, match="本金"):
        cross_revision_replay.register(lab, request, result)
