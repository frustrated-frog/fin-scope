from datetime import datetime
import json

import pytest

from finscope_market_data.paper import cross_job, cross_mechanism_study, personal_jobs, personal_profile, personal_study
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.personal_profile import Profile

NOW = datetime.fromisoformat("2026-12-14T21:10:00+08:00")
IMAGE = "sha256:" + "1" * 64
START = "2026-09-28"
END = "2026-12-11"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(personal_jobs, "dates", lambda *_: (START, END))
    monkeypatch.setattr(personal_jobs, "image_id", lambda: IMAGE)
    return personal_jobs.isolated(PaperLab(tmp_path / "general.db", None))


def read(lab, job):
    with lab.db() as db:
        row = db.execute("SELECT request FROM paper_job WHERE id=?", (job,)).fetchone()
    return json.loads(row[0])


def result(lab, req):
    program = req["programs"][0]
    phase = {"strategy": {"fees": 5, "fills": 1, "net": .01, "maximumDrawdown": .01},
                 "control": {"fees": 6, "fills": 1}, "orders": [], "controlOrders": [], "indexCurve": {END: 1.},
                 "curve": [[END, 1.01, .99]], "end": END, "capital": req["capital"]}
    row = {"versions": [], "funding": {"amount": req["capital"]}, "paperTier": "EXPLORATORY", "tierReasons": [],
               "portfolioAware": True, "selection": {"mode": "MARKET_DAILY"}, "name": program["name"],
               "hypothesis": program["hypothesis"], "validation": {"mechanism": "personal"},
               "execution": {"development": phase, "holdout": dict(phase, private="不传留出")}}
    return {"asOf": END, "image": IMAGE, "studies": {program["family"]: row}}


def test_unique_personal_jobs_and_accounts_never_write_to_general_lab(lab, monkeypatch):
    job = personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"]
    assert personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"] == job
    monkeypatch.setattr(personal_study, "evaluate", result)
    lab.jobs.study(job, read(lab, job))
    req = read(lab, job)
    personal_jobs.publish(lab, job, req, result(lab, req))
    with lab.db() as db:
        rows = db.execute("SELECT book,spec FROM paper_account JOIN paper_version USING(id)").fetchall()
        assert len(rows) == 2
        assert {json.loads(row["spec"])["rule"]["crossControl"] for row in rows} == {True, False}
        for row in rows:
            book = json.loads(row["book"])
            assert book["personalProfile"] == req["profile"] and book["profileRevision"] == 1
            assert book["cash"] == 10000 and not book["positions"] and not book["fills"]
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0
    assert not lab.source_path.exists()
    with pytest.raises(ValueError, match="指定"):
        personal_jobs.enqueue(lab, 1, "ADAPT", NOW)


def test_profile_change_during_replay_keeps_archive_without_starting_stale_books(lab, monkeypatch):
    job = personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"]
    personal_profile.save(lab, 1, Profile(capital=8000))
    monkeypatch.setattr(personal_study, "evaluate", result)
    lab.jobs.study(job, read(lab, job))
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_account").fetchone()
        assert "仅保留历史结果" in db.execute("SELECT result FROM paper_walk_result").fetchone()[0]
    assert personal_jobs.enqueue(lab, 2, "INDEPENDENT", NOW)["jobId"] != job
    with pytest.raises(ValueError, match="刷新"):
        personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)


def test_astra_schedule_opt_in_and_frozen_code_retry_only_sees_development(lab, monkeypatch):
    assert personal_jobs.schedule(lab, NOW) is None
    personal_profile.save(lab, 1, Profile(automatic=True))
    assert not personal_jobs.schedule(lab, NOW.replace(hour=19))
    monkeypatch.setattr(personal_study, "evaluate", result)
    first = personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"]
    lab.jobs.study(first, read(lab, first))
    job = personal_jobs.schedule(lab, NOW)["jobId"]
    assert personal_jobs.schedule(lab, NOW) is None
    messages = []

    def generate(model, message):
        messages.append(message)
        return personal_study.independent(START, 20)

    monkeypatch.setattr(personal_jobs, "invoke", generate)
    req = read(lab, job)
    assert req["priorDevelopment"] and "不传留出" not in str(req)
    monkeypatch.setattr(personal_study, "evaluate", lambda *_: (_ for _ in ()).throw(ValueError("缺行情")))
    with pytest.raises(ValueError, match="缺行情"):
        lab.jobs.study(job, req)
    assert "gem" in messages[0] and "整手" in messages[0] and "不传留出" not in messages[0]
    monkeypatch.setattr(personal_study, "evaluate", result)
    lab.jobs.study(job, read(lab, job))
    assert len(messages) == 1 and personal_jobs.schedule(lab, NOW)["jobId"] == job


def test_adaptation_locks_source_and_excludes_forbidden_fills_from_personal_book_only(lab):
    original = PaperLab(lab.source_path, None)
    program = personal_study.independent(START, 20).model_dump(mode="json")
    req = {"capital": 10000, "researchSource": {"id": "rotation"}, "programs": [program], "researchStart": START, "researchDate": END}
    parent = result(lab, req)
    study = parent["studies"][program["family"]]
    study["validation"]["mechanism"] = "rotation"
    study["selection"]["sessions"] = {START: {"ready": ["300001"], "weights": {"300001": .2}}}
    study["execution"]["method"] = cross_mechanism_study.METHOD
    for phase in ("development", "holdout"):
        sample = study["execution"][phase]
        sample.update(openingGaps={}, unresolved=[], actionErrors={}, orders=[{"code": "300001", "side": "BUY", "action": "成交"}])
        for leg in ("strategy", "control"):
            sample[leg].update(staleMarks=0, unresolvedActionDays=0, missingRaw=0)
    with original.db() as db:
        original.jobs.schema(db)
        db.execute("INSERT INTO paper_job(id,state,request,created,auto_key) VALUES(54,'DONE',?,?,?)",
                   (json.dumps(req), END, "daily-candidate:rotation"))
        cross_job.save(db, 54, parent)
    before = lab.source_path.read_bytes()
    job = personal_jobs.enqueue(lab, 1, "ADAPT", NOW, 54)["jobId"]
    assert read(lab, job)["programs"] == [program] and lab.source_path.read_bytes() == before
    selection = {"sessions": {START: {"ready": ["300001"], "weights": {}}}}
    assert personal_study.reference(study, selection, study["execution"], Profile())["holdout"]["blocked"] == 1
    selection["sessions"][START]["ready"] = []
    with pytest.raises(ValueError, match="时点输入"):
        personal_study.reference(study, selection, study["execution"], Profile())


def test_schedule_only_changes_keep_active_revision_and_in_flight_study(lab, monkeypatch):
    monkeypatch.setattr(personal_study, "evaluate", result)
    first = personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"]
    assert personal_profile.save(lab, 1, Profile(automatic=True)) == 1
    lab.jobs.study(first, read(lab, first))
    with lab.db() as db:
        assert personal_profile.current(db) == (1, Profile(automatic=True))
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 2
    assert personal_profile.save(lab, 1, Profile()) == 1
    assert personal_jobs.schedule(lab, NOW) is None
    assert personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"] == first
    assert personal_profile.save(lab, 1, Profile(capital=7000, automatic=True)) == 2
    with lab.db() as db:
        assert personal_profile.current(db) == (2, Profile(capital=7000, automatic=True))


def test_astra_detects_renamed_duplicate_and_isolates_other_profiles(lab, monkeypatch):
    monkeypatch.setattr(personal_study, "evaluate", result)
    seed = personal_study.lot_study(START, 20)
    messages = []

    def generate(_, message):
        messages.append(message)
        return seed.model_copy(update={"name": "不同名字", "code": seed.code + "\n# 只加注释" * len(messages)})

    monkeypatch.setattr(personal_jobs, "invoke", generate)
    job = personal_jobs.enqueue(lab, 1, "ASTRA", NOW)["jobId"]
    lab.jobs.study(job, read(lab, job))
    assert "forward" in messages[0] and "zeroLots" in messages[0]
    monkeypatch.setattr(personal_jobs, "dates", lambda *_: (START, "2026-12-14"))
    job2 = personal_jobs.enqueue(lab, 1, "ASTRA", NOW)["jobId"]
    with pytest.raises(ValueError, match="规则重复"):
        lab.jobs.study(job2, read(lab, job2))
    personal_profile.save(lab, 1, Profile(capital=7500))
    job3 = personal_jobs.enqueue(lab, 2, "ASTRA", NOW)["jobId"]
    assert not read(lab, job3)["priorDevelopment"] and not read(lab, job3)["feedback"]["samples"]


def test_six_slot_budget_filter_charges_a_minimum_fee_and_preserves_exit():
    row = dict(volatility_20=.02, relative_momentum_20=.04, momentum_5=0.)
    prices = {"600001": 14.95, "600002": 14.94, "688123": 8., "600003": 5.}
    ctx = dict(positionDetails={"600003": dict(stale=False, price=5., averageCost=6., holdingCalendarDays=1)},
               equity=10000, rows=dict.fromkeys(prices, row), rawCloses=prices, control=False)
    main = personal_study._budget(ctx)
    peer = personal_study._budget(dict(ctx, control=True))
    assert main["ranked"] == ["600002"] and peer["ranked"] == ["600001", "600002", "688123"]
    assert dict(main, ranked=[]) == dict(peer, ranked=[])


def cost_parent(lab, monkeypatch):
    def completed(lab, req):
        raw = result(lab, req)
        row = next(iter(raw["studies"].values()))
        row.update(personalProfile=req["profile"], personalAudit={})
        row["selection"]["sessions"] = {START: {"weights": {}}}
        row["execution"]["method"] = cross_mechanism_study.METHOD
        for part in ("development", "holdout"):
            leg = dict(net=0., fees=0., fills=0, meanExposure=0., maximumDrawdown=0., staleMarks=0,
                       unresolvedActionDays=0, missingRaw=0)
            row["execution"][part].update(strategy=leg, control=leg, tradeReview=dict(trades=[]),
                controlReview=dict(trades=[]), curve=[[END, 1., 1.]], openingGaps={}, actionErrors={}, unresolved=[],
                concentration={"strategy": {"peak": 0}, "control": {"peak": 0}},
                contributions=dict(net=0., feeEffect=0., residual=0.))
        return raw
    monkeypatch.setattr(personal_study, "evaluate", completed)
    parent = personal_jobs.enqueue(lab, 1, "INDEPENDENT", NOW)["jobId"]
    lab.jobs.study(parent, read(lab, parent))
    return parent


def test_cost_comparison_freezes_original_sandbox_reuses_archive_and_never_creates_books(lab, monkeypatch):
    from finscope_market_data.paper.desk_replay import PersonalCommand
    parent = cost_parent(lab, monkeypatch)
    cmd = PersonalCommand(operation="COST", revision=1)
    job = personal_jobs.enqueue(lab, 1, cmd.operation, NOW, parent)["jobId"]
    assert personal_jobs.enqueue(lab, 1, cmd.operation, NOW, parent)["jobId"] == job
    before, after = read(lab, parent), read(lab, job)
    assert after["programs"][0]["code"] == before["programs"][0]["code"]
    assert after["costParent"] == parent and "parent" not in after
    assert all(before[k] == after[k] for k in ("image", "profile", "researchStart", "researchDate"))
    response = personal_study.evaluate(lab, after)
    study = next(iter(response["studies"].values()))
    study["selection"]["sessions"][START]["control"] = {}
    study["execution"]["development"]["controlOrders"] = [{"code": "600001"}]
    with pytest.raises(ValueError, match="未复现"):
        personal_jobs.publish(lab, job, after, response)
    study["execution"]["development"]["controlOrders"] = []
    personal_jobs.publish(lab, job, after, response)
    assert not study["paperTier"] and "无法评估" in study["tierReasons"][0]
    assert study["validation"]["costStudy"]["holdout"]["net"] == 0
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 2
    assert before == read(lab, parent) and not lab.source_path.exists()
    with pytest.raises(ValueError, match="原策略"):
        personal_jobs.enqueue(lab, 1, "COST", NOW, job)
    personal_profile.save(lab, 1, Profile(capital=9000))
    with pytest.raises(ValueError, match="画像"):
        personal_jobs.enqueue(lab, 2, "COST", NOW, parent)


def test_cost_publication_rechecks_parent_digest(lab, monkeypatch):
    parent = cost_parent(lab, monkeypatch)
    job = personal_jobs.enqueue(lab, 1, "COST", NOW, parent)["jobId"]
    after = read(lab, job)
    with lab.db() as db:
        db.execute("UPDATE paper_walk_result SET result=json_set(result,'$.changed',1) WHERE job=?", (parent,))
    with pytest.raises(ValueError, match="档案已变化"):
        personal_jobs.publish(lab, job, after, personal_study.evaluate(lab, after))


def completed_cost(lab, monkeypatch):
    from finscope_market_data.paper import personal_cost_forward

    monkeypatch.setattr(personal_cost_forward, "image_id", lambda: IMAGE)
    parent = cost_parent(lab, monkeypatch)
    job = personal_jobs.enqueue(lab, 1, "COST", NOW, parent)["jobId"]
    request = read(lab, job)
    response = personal_study.evaluate(lab, request)
    study = next(iter(response["studies"].values()))
    study["selection"]["sessions"][START]["control"] = {}
    personal_jobs.publish(lab, job, request, response)
    return job


def test_cost_forward_same_source_separate_accounts_and_no_rewriting_history(lab, monkeypatch):
    from finscope_market_data.paper import (
        cross_live,
        personal_cost_forward,
        personal_desk,
        personal_micro,
        personal_portfolio,
    )
    from finscope_market_data.paper.cross_trial_report import report
    from finscope_market_data.paper.desk_replay import StudyQuery

    job = completed_cost(lab, monkeypatch)
    query = StudyQuery(version=1, mode="personalResearch", researchJob=job,
                       personal={"operation": "START_COST", "revision": 1})
    with lab.db() as db:
        history = list(map(tuple, db.execute("SELECT * FROM paper_walk_result")))
        accounts = list(map(tuple, db.execute("SELECT * FROM paper_account")))
    assert personal_desk.handle(lab, query, NOW) == {"jobId": job}
    rows = cross_live.accounts(lab)[-2:]
    assert len({r["started"] for r in rows}) == 1
    for i, row in enumerate(rows):
        book, rule = json.loads(row["book"]), json.loads(row["spec"])["rule"]
        assert book["cash"] == 10000 and book["fills"] == 0 and not book["positions"]
        assert book["costTrial"]["firstDay"] == "2026-12-15"
        assert book["costTrial"]["control"] == bool(i)
        assert rule["code"] == read(lab, job)["programs"][0]["code"]
        assert rule.get("crossParentControl", False) == rule["crossControl"] == bool(i)
        runtime = personal_micro.runtime_for(None, Profile(), rule, book["costTrial"])
        assert isinstance(runtime, personal_micro.CostRuntime) == (not i)
        with pytest.raises(ValueError, match="冻结"):
            personal_micro.runtime_for(None, Profile(), rule, dict(book["costTrial"], threshold=.03))
        with pytest.raises(ValueError, match="组合"):
            personal_portfolio.configure(lab, 1, [row["id"]], NOW)
    with lab.db() as db:
        assert list(map(tuple, db.execute("SELECT * FROM paper_walk_result"))) == history
        assert list(map(tuple, db.execute("SELECT * FROM paper_account ORDER BY id LIMIT 2"))) == accounts
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0
        db.execute("UPDATE paper_account SET book=json_set(book,'$.cash',300) WHERE id=?", (rows[0]["id"],))
    monkeypatch.setattr(personal_cost_forward, "image_id", lambda: pytest.fail("已有账户不重新开户"))
    assert personal_desk.handle(lab, query, NOW) == {"jobId": job}
    assert len(cross_live.accounts(lab)) == 4
    assert json.loads(cross_live.accounts(lab)[2]["book"])["cash"] == 300
    assert len(report(lab, job, "holdout", "forward")["rows"]) == 2


def test_cost_forward_rejects_wrong_job_image_revision_or_changed_record(lab, monkeypatch):
    from finscope_market_data.paper import personal_cost_forward as forward

    job = completed_cost(lab, monkeypatch)
    with pytest.raises(ValueError, match="已完成"):
        forward.start(lab, 1, job - 1, NOW)
    monkeypatch.setattr(forward, "image_id", lambda: "changed")
    with pytest.raises(ValueError, match="镜像"):
        forward.start(lab, 1, job, NOW)

    def change():
        with lab.db() as db:
            db.execute("UPDATE paper_walk_result SET result=json_set(result,'$.studies.LOW_RISK.name','修改') WHERE job=?", (job,))
        return IMAGE

    monkeypatch.setattr(forward, "image_id", change)
    with pytest.raises(ValueError, match="变化"):
        forward.start(lab, 1, job, NOW)
    personal_profile.save(lab, 1, Profile(capital=9000))
    with pytest.raises(ValueError, match="画像"):
        forward.start(lab, 1, job, NOW)
    with lab.db() as db:
        assert not forward.versions(db, job)


def test_cost_pair_persists_together_and_rolls_back_on_a_stale_revision(lab, monkeypatch):
    from finscope_market_data.paper import cross_live, personal_cost_forward

    job = completed_cost(lab, monkeypatch)
    personal_cost_forward.start(lab, 1, job, NOW)
    a, b = cross_live.accounts(lab)[-2:]
    point = {"at": "2026-12-15T09:35:00+08:00", "events": []}
    waiting = {}
    assert not cross_live.write_matched(lab, waiting, a, json.loads(a["book"]), "开盘", point)
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
        db.execute("UPDATE paper_account SET revision=revision+1 WHERE id=?", (b["id"],))
    assert not cross_live.write_matched(lab, waiting, b, json.loads(b["book"]), "开盘", point)
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
        assert db.execute("SELECT revision FROM paper_account WHERE id=?", (a["id"],)).fetchone()[0] == 0
    for row in cross_live.accounts(lab)[-2:]:
        cross_live.write_matched(lab, waiting, row, json.loads(row["book"]), "开盘", point)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 2
