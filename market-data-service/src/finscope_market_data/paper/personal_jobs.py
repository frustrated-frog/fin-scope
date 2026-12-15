"""Private paper-job namespace. The general worker never sees personal requests or balances."""
import asyncio
import json
import logging
from datetime import datetime, time, timedelta

from ..forecast.trading_calendar import previous_session
from ..research_archive import DB_NAME
from . import cross_job, personal_cost_study, personal_feedback, personal_profile, personal_study
from .cross_execution import ArchivedTape
from .cross_protocol import DynamicProgram
from .engine import SHANGHAI
from .lab import PaperLab
from .python_runtime import image_id
from .research import Program, ResearchJobs, invoke

log = logging.getLogger(__name__)


def isolated(source):
    lab = PaperLab(source.path.with_name("personal-simulation.db"), source.router, source.jobs.archive,
                   source.jobs.history_provider, index_store=source.index_store, name_lookup=source.name_lookup)
    if lab.path == source.path:
        raise ValueError("个人研究必须使用独立账本")
    lab.source_path = source.path
    lab.jobs = PersonalJobs(lab, source.jobs.archive, source.jobs.history_provider)
    return lab


def dates(root, today):
    path = root / DB_NAME
    if not path.is_file():
        raise ValueError("缺少历史估值档案")
    with ArchivedTape.read(path) as db:
        days = [r[0] for r in db.execute(
            "SELECT DISTINCT day FROM valuation WHERE day<? ORDER BY day DESC LIMIT 50", (str(today),))]
    if len(days) < 50:
        raise ValueError("专项研究需要至少 50 个已归档的交易日")
    return days[-1], days[0]


def development(db, revision):
    records = db.execute("""SELECT w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state='DONE' AND json_extract(j.request,'$.revision')=?
          AND json_extract(j.request,'$.personalStudy')<>'COST' ORDER BY j.id DESC LIMIT 5""", (revision,))
    evidence = []
    for record, in records:
        study = next(iter(json.loads(record)["studies"].values()))
        sample = study["execution"]["development"]
        m = sample["strategy"]
        evidence.append({"name": study["name"], "hypothesis": study["hypothesis"], "end": sample["end"],
                         "capital": sample["capital"], "fees": m["fees"], "fills": m["fills"],
                         "net": m["net"], "drawdown": m["maximumDrawdown"]})
    return evidence


def direction(db, revision, reports, *, lots=False):
    recent = db.execute("""SELECT json_extract(request,'$.feedback.topic') FROM paper_job
        WHERE state='DONE' AND json_extract(request,'$.revision')=?
        AND json_type(request,'$.feedback.topic')='text' ORDER BY id DESC LIMIT 5""", (revision,))
    return personal_feedback.brief(reports, [r[0] for r in recent], lots=lots)


def enqueue(lab, revision, kind, now, parent=None):
    if kind == "COST":
        return personal_cost_study.enqueue(lab, revision, parent)
    if kind not in ("ADAPT", "INDEPENDENT", "ASTRA", "LOTS") or (kind == "ADAPT") != bool(parent):
        raise ValueError("请指定个人研究类型，只有适配或成本对照可指定原研究")
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN")
        profile = personal_profile.require(db, revision)
        evidence = development(db, revision) if kind == "ASTRA" else []
        if kind in ("ASTRA", "LOTS"):
            reports = personal_feedback.reviews(db, revision, lab.index_store, now)
            feedback = direction(db, revision, reports, lots=kind == "LOTS")
    request = {"personalStudy": kind, "revision": revision, "profile": profile.model_dump(),
               "capital": profile.capital, "portfolioAware": True, "mechanism": "personal"}
    if parent:
        original, _, lock = personal_study.original(lab.source_path, parent)
        request.update(parent=parent, lock=lock, programs=original["programs"], mechanism=lock["mechanism"],
                       researchStart=original["researchStart"], researchDate=original["researchDate"])
    else:
        start, end = dates(lab.path.parent, now.date())
        request.update(researchStart=start, researchDate=end, holdoutDays=20)
        if kind == "INDEPENDENT":
            request["programs"] = [personal_study.independent(start, 20).model_dump(mode="json")]
        else:
            request["feedback"] = feedback
            if kind == "LOTS":
                request["programs"] = [personal_study.lot_study(start, 20).model_dump(mode="json")]
            else:
                request["priorDevelopment"] = evidence
    key = f"personal:v1:{revision}:{kind}:{parent or request['researchDate']}"
    return lab.jobs.submit(request, key)


def publish(lab, job, request, result):
    program = DynamicProgram.model_validate(request["programs"][0])
    row = result["studies"][program.family]
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        record = db.execute("SELECT state,request FROM paper_job WHERE id=?", (job,)).fetchone()
        if not record or json.loads(record["request"]) != request:
            raise ValueError("个人研究任务与冻结输入不符")
        if record["state"] == "DONE":
            return
        if request["personalStudy"] == "COST":
            personal_cost_study.verify(db, request, row)
        revision, profile = personal_profile.current(db)
        if revision == request["revision"] and row["paperTier"]:
            frozen = personal_profile.Profile.model_validate(request["profile"])
            if not profile.same_terms(frozen) or profile.capital != row["funding"]["amount"]:
                raise ValueError("个人研究画像与模拟本金不符")
            row["versions"] = cross_job.publish(lab.jobs, db, job, program, request["image"], row, Program,
                                                paired=True, origin="个人专项 · " + program.name)
            for version in row["versions"]:
                db.execute("""UPDATE paper_account SET book=json_set(book,'$.personalProfile',json(?),
                           '$.profileRevision',?) WHERE id=?""", (frozen.model_dump_json(), revision, version["id"]))
        elif revision != request["revision"]:
            row["tierReasons"].append("研究期间画像已更新，仅保留历史结果")
            row["paperTier"] = None
        cross_job.save(db, job, result)
        msg = "已开启独立主策略和对照模拟" if row["versions"] else "已归档历史对照"
        db.execute("UPDATE paper_job SET state='DONE',log=json_insert(log,'$[#]',?) WHERE id=?", (msg, job))


class PersonalJobs(ResearchJobs):
    def schema(self, db):
        super().schema(db)
        personal_feedback.schema(db)

    async def process(self, job, request):
        await asyncio.to_thread(self.study, job, request)

    def study(self, job, request):
        self.update(job, "CODING", "检查个人研究源码及执行镜像")
        image = image_id()
        if request.get("lock", {}).get("image", image) != image or request.get("image", image) != image:
            raise ValueError("执行镜像与冻结版本不一致")
        if not request.get("programs"):
            if request["personalStudy"] != "ASTRA":
                raise ValueError("个人研究缺少策略源码")
            program = personal_study.author(invoke, request)
            with self.lab.db() as db:
                prior = db.execute("""SELECT id,json_extract(request,'$.programs[0]') FROM paper_job
                    WHERE state='DONE' AND json_extract(request,'$.revision')=?
                      AND json_extract(request,'$.personalStudy')='ASTRA'""", (request["revision"],))
                for other, raw in prior:
                    if personal_study.same_rule(program, json.loads(raw)):
                        raise ValueError(f"与个人研究 R{other} 的初筛和规则重复，请重试生成新假设")
            request["programs"] = [program.model_dump(mode="json")]
        request["image"] = image
        with self.lab.db() as db:
            db.execute("UPDATE paper_job SET request=? WHERE id=?", (cross_job.encoded(request), job))
        self.update(job, "DEVELOPMENT", "个人主策略和对照按未复权五分钟开盘独立回放")
        result = personal_study.evaluate(self.lab, request)
        publish(self.lab, job, request, result)


def schedule(lab, now):
    if now.hour >= 17 or now.hour < 9:
        personal_feedback.record(lab, now)
    if now.time() < time(20) or previous_session(now.date() + timedelta(days=1)) != now.date():
        return None
    with lab.db() as db:
        revision, profile = personal_profile.current(db)
        if not profile.automatic:
            return None
        lab.jobs.schema(db)
        if db.execute("SELECT 1 FROM paper_job WHERE state NOT IN ('DONE','FAILED','CONCLUDED')").fetchone():
            return None
    return enqueue(lab, revision, "ASTRA", now)


async def automatic(lab, stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(schedule, lab, datetime.now(SHANGHAI))
        except Exception:
            log.exception("个人专项研究调度失败")
        try:
            await asyncio.wait_for(stop.wait(), 300)
        except TimeoutError:
            pass
