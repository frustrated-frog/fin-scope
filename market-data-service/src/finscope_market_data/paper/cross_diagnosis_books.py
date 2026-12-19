"""Publish a reviewed pair into the existing local paper engine. Never reuse the parent's books."""

import json
from copy import deepcopy
from datetime import datetime

from . import cross_diagnosis_plan as plan
from . import cross_diagnosis_trial as trial
from . import cross_enrollment, cross_hypothesis, cross_job
from . import cross_experiment_archive as archive
from .cross_protocol import DynamicProgram
from .engine import SHANGHAI
from .python_runtime import image_id
from .research import Program

ORIGIN = "Astra · 单规则探索模拟"


def key(parent):
    return f"{plan.PROTOCOL}:{parent}"


def eligibility(prior, sealed, history):
    identity, _, parent = prior
    frozen, row = sealed["result"], history["result"]
    if (
        sealed["identity"] != identity
        or history["identity"] != {"plan": sealed["digest"]}
        or history["createdAt"] < sealed["createdAt"]
        or row["versions"]
        or row["revisionOf"]["job"] != identity["parent"]
        or row["family"] != identity["family"]
        or row["funding"] != parent["funding"]
        or row["paperTier"] != cross_enrollment.PaperTier.EXPLORATORY
        or not cross_enrollment.assess(row)[0]
    ):
        raise ValueError("仅可登记两段核平且有有效对照的独立探索研究")
    trial.validate(parent, row)
    test = row["revisionTest"]
    if any(test.get(k) != v for k, v in frozen["plan"].items()):
        raise ValueError("历史评价与冻结假设不符")
    execution = row.get("dailyExecution") or row["execution"]
    for phase in trial.PHASES:
        result = cross_hypothesis.evaluate(
            execution[phase], frozen["plan"]["metric"], frozen["capital"], row["revisionEffect"][phase]
        )
        if "met" not in result or result != test[phase]:
            raise ValueError("两段都需有新增规则触发和实际成交差异")


def contract(prior, sealed, history):
    identity, original, _ = prior
    frozen = sealed["result"]
    program = frozen["candidate"]
    marker = {
        "protocol": plan.PROTOCOL,
        "parent": identity["parent"],
        "plan": sealed["digest"],
        "history": history["digest"],
        "window": frozen["window"],
        "frozenAt": sealed["createdAt"],
        "parentCode": archive.digest(original["programs"][0]["code"]),
        "childCode": archive.digest(program["code"]),
    }
    return {
        **original,
        "origin": ORIGIN,
        "programs": [program],
        "autoStart": False,
        "researchOnly": True,
        "diagnosisTrial": marker,
        "revisionPlan": frozen["plan"],
        "direction": {
            **original["direction"],
            "hypothesis": program["hypothesis"],
            "falsifier": program["falsifier"],
            "comparison": program["controlDescription"],
        },
        "researchSource": {**original["researchSource"], "title": program["name"], "idea": program["hypothesis"]},
    }


def attach(db, versions, marker, job, started):
    """Called inside the registration transaction, before the new versions become visible."""
    for leg in versions:
        trace = {
            "job": job,
            "plan": marker["plan"],
            "control": leg["control"],
            "window": marker["window"],
            "days": {},
        }
        updated = db.execute(
            """
            UPDATE paper_account SET started=?, book=json_insert(book,'$.diagnosisTrial',json(?))
            WHERE id=? AND revision=0 AND json_type(book,'$.diagnosisTrial') IS NULL
              AND NOT EXISTS (SELECT 1 FROM paper_point WHERE id=?)
        """,
            (started, cross_job.encoded(trace), leg["id"], leg["id"]),
        )
        if updated.rowcount != 1:
            raise ValueError("实验账户必须全新且尚未结算")


def register(lab, parent):
    """Re-read both immutable archives and the current parent before creating any state."""
    folder = plan.folder(lab.path.parent, parent)
    now = datetime.now(SHANGHAI)
    with trial.ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        prior = plan.parent(db, parent)
    if not (folder / "plan.json").exists():
        raise ValueError("尚未冻结该研究的实验方案")
    sealed = plan.seal(lab, prior, now)
    history = archive.read(folder / "history.json", {"plan": sealed["digest"]})
    if not history or datetime.fromisoformat(history["createdAt"]) > now:
        raise ValueError("两段尚未完成历史复验")
    eligibility(prior, sealed, history)
    identity, original, _ = prior
    request = contract(prior, sealed, history)
    program = DynamicProgram.model_validate(request["programs"][0])
    if image_id() != identity["image"]:
        raise ValueError("本地策略镜像与已核验的版本不一致")
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        if plan.parent(db, parent)[0] != identity:
            raise ValueError("登记前原版研究发生变化")
        existing = db.execute("SELECT id, request FROM paper_job WHERE auto_key=?", (key(parent),)).fetchone()
        if existing:
            if json.loads(existing[1]) != request:
                raise ValueError("该原版已有另一份冻结实验")
            return existing[0]
        created = datetime.now(SHANGHAI).isoformat()
        job = db.execute(
            """
            INSERT INTO paper_job(state,request,created,auto_key,log) VALUES('DONE',?,?,?,?)
        """,
            (
                cross_job.encoded(request),
                created,
                key(parent),
                cross_job.encoded(["单规则复验完成，等待首次共同收盘"]),
            ),
        ).lastrowid
        row = deepcopy(history["result"])
        row["versions"] = cross_job.publish(
            lab.jobs,
            db,
            job,
            program,
            identity["image"],
            row,
            Program,
            paired=True,
            original=original["programs"][0],
            origin=ORIGIN,
        )
        started = datetime.now(SHANGHAI).isoformat()
        attach(db, row["versions"], request["diagnosisTrial"], job, started)
        result = {
            "asOf": request["researchDate"],
            "image": identity["image"],
            "funding": {program.family: row["funding"]},
            "studies": {program.family: row},
        }
        cross_job.save(db, job, result)
        return job
