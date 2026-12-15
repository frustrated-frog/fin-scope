"""Freeze one private main strategy and compare only its opening execution rule."""
import json
from hashlib import sha256

from . import cross_mechanism_study, cross_revision, personal_costs, personal_micro
from .cross_protocol import DynamicProgram
from .personal_profile import Profile, require


def freeze(db, revision, parent):
    record = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.revision')=?
          AND json_extract(j.request,'$.personalStudy') IN ('ADAPT','INDEPENDENT','ASTRA','LOTS')""",
        (parent, revision)).fetchone()
    if not record:
        raise ValueError("请选择当前画像下已完成的个人原策略，不可重复叠加成本规则")
    original, result = map(json.loads, record)
    program, = original["programs"]
    study = result["studies"][program["family"]]
    if (not original.get("image") or result["image"] != original["image"]
            or study["execution"]["method"] != cross_mechanism_study.METHOD
            or study["personalProfile"] != original["profile"]
            or original["capital"] != original["profile"]["capital"]):
        raise ValueError("原研究画像、撮合方式或执行镜像不一致")
    variant = DynamicProgram.model_validate(dict(program,
        name=f"小额调仓对照 · R{parent}",
        hypothesis="按开盘价估算，略过最低佣金占比至少 0.5% 的加仓与被动减仓，能否改善扣费收益？",
        adaptation="只处理已有持仓的部分调仓。保留建仓、清仓、主动减仓和仓位约束，未用现金不再分配。",
        controlDescription=f"独立复现 R{parent} 原主策略「{program['name']}」，使用相同源码、画像与日期。",
        falsifier="若留出段未触发、扣费收益未提高或最大回撤扩大，则不支持该规则。复用历史区间，仅供探索。"))
    request = {k: original[k] for k in ("revision", "profile", "capital", "portfolioAware", "mechanism",
                                        "researchStart", "researchDate", "image")}
    lock = dict(image=request["image"], digest=sha256("\n".join(record).encode()).hexdigest(),
                rule=personal_micro.RULE, threshold=personal_costs.MICRO_RATE)
    request.update(personalStudy="COST", costParent=parent, lock=lock, programs=[variant.model_dump(mode="json")])
    return request, study


def enqueue(lab, revision, parent):
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN")
        profile = require(db, revision)
        request, _ = freeze(db, revision, parent)
        if not profile.same_terms(Profile.model_validate(request["profile"])):
            raise ValueError("原研究与当前画像不一致")
    key = f"personal:{personal_micro.RULE}:{revision}:{parent}:{request['lock']['digest']}"
    return lab.jobs.submit(request, key)


def locked_parent(db, request):
    expected, parent = freeze(db, request["revision"], request["costParent"])
    if expected != request:
        raise ValueError("小额调仓冻结版本或原始档案已变化")
    return parent


def contracts(lab, request):
    with lab.db() as db:
        parent = locked_parent(db, request)
    return {day: session["contracts"] for day, session in parent["selection"]["sessions"].items()}


def verify(db, request, row):
    from .cross_opening_study import effects

    cross_revision.verify_comparison(locked_parent(db, request), row)
    comparison = {}
    for phase in cross_revision.PHASES:
        sample = row["execution"][phase]
        for control in (False, True):
            info = personal_costs.historical(sample, control)
            if info.get("reason") or not info["concentration"]:
                raise ValueError(info.get("reason") or "缺少收盘集中度")
        comparison[phase] = effects(sample, request["capital"])
    hold = comparison["holdout"]
    if not hold["retained"]:
        reason = "留出段没有略过调仓，无法评估规则增益"
    elif hold["net"] <= 0 or hold["drawdown"] > 0:
        reason = "留出段未同时满足扣费收益提高和最大回撤不扩大"
    else:
        reason = "留出段扣费收益提高且最大回撤未扩大，仍需新样本验证"
    row["validation"]["costStudy"] = comparison
    row.update(paperTier=None, tierReasons=[reason, "复用原研究区间，仅作历史对照，不开模拟账户"])
