"""Opt-in forward pairs for a verified personal execution experiment. Never edit its replay."""
import json
from datetime import timedelta

from ..forecast.trading_calendar import next_session, previous_session
from . import cross_job, personal_cost_study, personal_profile
from .cross_protocol import DynamicProgram
from .python_runtime import image_id
from .research import Program


def versions(db, job):
    rows = db.execute("""SELECT t.version, t.control, a.started, a.lifecycle,
        json_extract(a.book, '$.personalProfile.capital') capital, json_extract(a.book,'$.costTrial') trial
        FROM paper_simulation_tier t JOIN paper_account a ON a.id=t.version WHERE t.job=?
        ORDER BY t.control""", (job,)).fetchall()
    if not rows:
        return []
    if len(rows) != 2 or [r[1] for r in rows] != [0, 1] or rows[0][2] != rows[1][2]:
        raise ValueError("成本模拟配对不完整，禁止重复开户")
    result = []
    for account, control, started, lifecycle, capital, raw in rows:
        trial = json.loads(raw or "{}")
        if trial.get("job") != job or trial.get("control") != bool(control):
            raise ValueError("成本模拟与研究编号不符")
        result.append({"id": account, "capital": capital, "control": bool(control), "started": started, "lifecycle": lifecycle})
    return result


def load(db, revision, job):
    profile = personal_profile.require(db, revision)
    entry = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
        WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.personalStudy')='COST'
        AND json_extract(j.request,'$.revision')=?""", (job, revision)).fetchone()
    if not entry:
        raise ValueError("请先选择当前画像已完成的小额调仓对照")
    request, result = map(json.loads, entry)
    candidate = DynamicProgram.model_validate(request["programs"][0])
    row = result["studies"][candidate.family]
    if (result["image"] != request["image"] or row["personalProfile"] != request["profile"]
            or row["funding"]["amount"] != profile.capital or not row["validation"].get("costStudy")
            or row["validation"]["mechanism"] != request["mechanism"]
            or not profile.same_terms(personal_profile.Profile.model_validate(request["profile"]))):
        raise ValueError("成本研究的执行环境、来源或个人画像不符")
    return request, candidate, row


def start(lab, revision, job, now):
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN")
        request, candidate, row = load(db, revision, job)
        if versions(db, job):
            return {"jobId": job}
        personal_cost_study.verify(db, request, row)
        parent = db.execute("SELECT json_extract(request,'$.programs[0]') FROM paper_job WHERE id=?",
                            (request["costParent"],)).fetchone()[0]
    # Use the regular evening / pre-open decision window. Never credit a partial first day.
    close = previous_session(now.date() + timedelta(days=int(now.hour >= 9)))
    first = next_session(close) if close else None
    if not first or str(first) <= request["researchDate"]:
        raise ValueError("需要历史区间结束后的有效前向交易日")
    if image_id() != request["image"]:
        raise ValueError("当前执行镜像与冻结研究不一致")
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        fresh, _, saved = load(db, revision, job)
        if versions(db, job):
            return {"jobId": job}
        if fresh != request or saved != row:
            raise ValueError("开户期间研究档案发生变化")
        personal_cost_study.locked_parent(db, request)
        row.update(paperTier="EXPLORATORY", tierReasons=[row["tierReasons"][0], "独立前向成本实验，不参与统一组合"])
        trial = dict(job=job, parent=request["costParent"], firstDay=str(first), **request["lock"])
        row["validation"]["costForward"] = trial
        pair = cross_job.publish(lab.jobs, db, job, candidate, request["image"], row, Program,
                                 paired=True, opened_at=now.isoformat(), original=json.loads(parent),
                                 origin=f"个人成本前向 · R{job}")
        for leg in pair:
            data = json.dumps(dict(trial, control=leg["control"]))
            updated = db.execute("""UPDATE paper_account SET book=json_set(book,'$.personalProfile',json(?),
                '$.profileRevision',?,'$.costTrial',json(?)) WHERE id=? AND revision=0""",
                (json.dumps(request["profile"]), revision, data, leg["id"]))
            if updated.rowcount != 1:
                raise ValueError("未完成成本账户初始化")
        db.execute("UPDATE paper_job SET log=json_insert(log,'$[#]',?) WHERE id=?",
                   ("已开启独立成本前向配对，仅使用新增行情", job))
    return {"jobId": job}
