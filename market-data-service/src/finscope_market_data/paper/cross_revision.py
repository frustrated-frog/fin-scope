"""Schedule and verify an independent revision against its frozen five-minute parent."""
from datetime import datetime, time
from hashlib import sha256
import json

from . import cross_enrollment, cross_flow_snapshot, cross_forward_review, cross_mechanism_study, cross_pnl, cross_revision_evidence
from .engine import SHANGHAI, money
from . import cross_hypothesis, cross_research_feedback

INPUTS = {
    "contracts": ("rows 只含当天订单或风险关联证券。order_event 为 NEW 或 BLOCKED。BLOCKED 可能没有其他字段，"
                  "必须排除并按原规则退出。不在 rows 的持仓按原持仓规则处理。不可假定消息在开盘前可见。"),
    "migration": ("prior_flows 为决策日前连续六个交易日的净流入或空值。migration 可能缺失，"
                  "存在时含 recent 个股近窗强度、sector 行业强度、spread 行业领先幅度、breadth 正流入比例和 crossed 布尔值。"),
    "inflow": "prior_flows 为决策日前连续三个交易日的主力净流入（按日期升序），缺失为 None。",
    "rotation": "使用当时已知的行业和日线截面，成交额不能直接当作资金净流入。",
    "reversal": "使用收盘时已知的历史行情和财报，保持披露与业绩排除条件。",
}
PHASES = ("development", "holdout")
FORWARD_STEP = 5
MAX_DATA_RETRIES = 2


def parent_record(db, job):
    row = db.execute("""SELECT j.request,w.result,j.created FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.id=? AND j.state='DONE' AND j.auto_key GLOB 'daily-candidate:*'""", (job,)).fetchone()
    if not row:
        return None
    request, result = map(json.loads, row[:2])
    if len(request.get("programs", [])) != 1 or request.get("revisionTrigger"):
        return None
    program = request["programs"][0]
    study = result["studies"].get(program["family"], {})
    key = (study.get("validation") or {}).get("mechanism")
    if (key not in INPUTS or request.get("researchSource", {}).get("id") != key
            or study["execution"].get("method") != cross_mechanism_study.METHOD
            or program["cadence"] != "DAILY" or study["selection"]["mode"] != "MARKET_DAILY"
            or request["capital"] != study["funding"]["amount"] or result["asOf"] != request["researchDate"]
            or not result.get("image") or study.get("error")):
        return None
    digest = sha256((row[0] + "\n" + row[1]).encode()).hexdigest()
    study["_recordedAt"] = row[2]
    return request, study, dict(mechanism=key, image=result["image"], digest=digest)


def previous(db, job, now):
    rows = db.execute("""SELECT j.id,j.request,w.result,j.state FROM paper_job j LEFT JOIN paper_walk_result w ON w.job=j.id
        WHERE (j.auto_key GLOB 'daily-mechanism-revision:*' OR j.auto_key GLOB 'verified-replay:*') AND j.created<?
        AND json_extract(j.request,'$.dynamicParent.job')=? ORDER BY j.id DESC""", (now.isoformat(), job))
    history, attempts = [], []
    for child, raw, result, state in rows:
        request = json.loads(raw)
        if not request.get("replayOf"):
            history.append(request)
        if state != "DONE" or not result or len(attempts) >= 4:
            continue
        row = next(iter(json.loads(result)["studies"].values()), None)
        if row and row.get("validation", {}).get("revision"):
            sample = row["execution"]["development"]
            attempts.append(dict(job=child, name=row["name"], adaptation=row["adaptation"],
                                 differences=row["validation"]["revision"]["comparison"]["development"],
                                 sameOrders=sample["orders"] == sample["controlOrders"],
                                 **cross_research_feedback.previous_test(row, now)))
            attribution = cross_pnl.historical(sample)
            if not attribution.get("reason"):
                attempts[-1]["pnlAttribution"] = attribution
    return history, attempts


def new_settlements(current, earlier):
    if current["days"] < earlier["days"] + FORWARD_STEP:
        return False
    return any(event["at"][:10] > earlier["end"] for side in ("strategy", "control")
               for event in current[side]["recentOrders"])


def choose(db, now, cutoff, store=None):
    """Prefer newly settled pairs, then a first development-only investigation of an untouched parent."""
    rows = db.execute("""SELECT id FROM paper_job WHERE state='DONE' AND auto_key GLOB 'daily-candidate:*'
        AND created<? AND json_extract(request,'$.researchDate')<? ORDER BY id DESC LIMIT 12""",
                      (now.isoformat(), str(cutoff.date())))
    choices = []
    for job, in rows:
        record = parent_record(db, job)
        if not record:
            continue
        request, study, lock = record
        history, attempts = previous(db, job, now)
        versions = study["versions"]
        live = cross_revision_evidence.forward(db, versions, cutoff)
        if live:
            live["forwardReview"] = cross_forward_review.brief(
                cross_forward_review.review(db, store, job, study, cutoff))
            earlier = next((r["dynamicParent"]["diagnosis"] for r in history
                            if r["revisionTrigger"]["kind"] == "FORWARD"), None)
            if earlier and not new_settlements(live, earlier):
                continue
            evidence = live
        elif not history:
            evidence = cross_revision_evidence.development(study["execution"]["development"],
                                                           study["selection"]["sessions"])
        else:
            continue
        if not evidence:
            continue
        parent = dict(job=job, program=request["programs"][0], capital=request["capital"], pool="MARKET_DAILY",
                      through=request["researchDate"], diagnosis=evidence, priorDevelopment=attempts)
        main = next((v for v in versions if not v["control"]), None)
        if main:
            parent["version"] = main["id"]
        trigger = dict(job=job, kind="FORWARD" if live else "DEVELOPMENT", through=evidence["end"])
        parent["observations"] = cross_research_feedback.mechanism(parent, trigger)
        if (parent["observations"] and study.get("portfolioAware") and "personalStudy" not in request
                and study["_recordedAt"] < cutoff.isoformat() and getattr(store, "path", None)):
            from . import cross_decay_feedback
            execution = study["execution"]
            parent["observations"].extend(cross_decay_feedback.development(
                store, job, parent["program"]["family"], execution["development"], parent["capital"], cutoff,
                execution.get("unavailableDates", {}), signal=study.get("development"), source="五分钟"
            ))
        siblings = [r["programs"][0] for r in history if r.get("programs")]
        verdict = evidence.get("forwardReview", {}).get("verdict")
        rank = (bool(live), -len(history), verdict == cross_forward_review.Verdict.REVIEW,
                verdict == cross_forward_review.Verdict.PRIORITY, job)
        choices.append((rank, parent, trigger, lock, siblings))
    return max(choices, key=lambda item: item[0], default=None)


def queue(jobs, now):
    key = "daily-mechanism-revision:" + str(now.date())
    cutoff = datetime.combine(now.date(), time(15), SHANGHAI)
    with jobs.lab.db() as db:
        jobs.schema(db)
        existing = db.execute("SELECT id FROM paper_job WHERE auto_key=?", (key,)).fetchone()
        if existing:
            return {"jobId": existing[0]}
        candidate = choose(db, now, cutoff, jobs.lab.index_store)
    if not candidate:
        return None
    _, parent, trigger, lock, siblings = candidate
    amount = parent["capital"]
    return jobs.submit(dict(
        dailyPython=True, researchSdk=5, researchDate=parent["through"], researchStart=parent["program"]["start"],
        researchCutoff=cutoff.isoformat(), feedbackThrough=cutoff.isoformat(), researchFeedback=[],
        origin=f"Astra · 五分钟成交复盘迭代 #{parent['job']}", autoStart=False, strategyCapital=True,
        capital=amount, funding=dict(amount=amount, reason=f"与原研究 #{parent['job']} 同本金独立核算"),
        revisionTrigger=trigger, dynamicParent=parent, mechanismRevision=lock, priorRevisions=siblings,
        fillRaw=True,
    ), key)


def verify_parent(jobs, request, image, candidate):
    parent = request["dynamicParent"]
    with jobs.lab.db() as db:
        record = parent_record(db, parent["job"])
    if not record or record[2] != request["mechanismRevision"] or record[2]["image"] != image:
        raise ValueError("五分钟原研究档案或执行环境发生变化，停止比较")
    frozen, study, _ = record
    program = frozen["programs"][0]
    actual = candidate.model_dump(mode="json")
    if (parent["program"] != program or request["capital"] != frozen["capital"]
            or request["funding"]["amount"] != frozen["capital"] or request["researchDate"] != frozen["researchDate"]
            or request["researchStart"] != program["start"] or request["direction"]["pool"] != "MARKET_DAILY"
            or any(actual[k] != program[k] for k in ("family", "start", "holdoutDays", "cadence", "screen"))):
        raise ValueError("原策略源码、日期、初筛、频率或本金不一致")
    return study


class IncompleteRevision(ValueError):
    """Missing quotes and entitlements are retryable without changing the frozen rules."""

    def __init__(self, gaps):
        self.gaps = gaps
        openings = sum(len(days) for g in gaps.values() for days in (g["openingGaps"] or {}).values())
        rights = sum(len(g["unresolved"] or []) for g in gaps.values())
        super().__init__(f"五分钟行情、估值或权益不完整（{'、'.join(gaps)}），开盘缺 {openings} 个证券日，"
                         f"权益未决 {rights} 个证券日，请补齐后重试冻结版本")


def defer_missing_data(jobs, job, request, error, now):
    """Only an automatic, already frozen comparison may resume on a later evening."""
    retries = request.get("dataRetries", 0)
    exhausted = retries >= MAX_DATA_RETRIES
    state = "FAILED" if exhausted else "WAITING_DATA"
    note = ("补查次数已用完，保留缺口清单" if exhausted
            else f"等待后续交易日晚间补查 {retries + 1}/{MAX_DATA_RETRIES}")
    with jobs.lab.db() as db:
        changed = db.execute("""
            UPDATE paper_job SET state=?, request=json_set(request,
                '$.dataRetries',?, '$.checkedDay',?, '$.dataGaps',json(?)), log=json_insert(log,'$[#]',?)
            WHERE id=? AND auto_key GLOB 'daily-mechanism-revision:*' AND state='DEVELOPMENT'
              AND json_array_length(request, '$.programs')=1
              AND coalesce(request->>'$.dataRetries',0)=?
        """, (state, min(retries + 1, MAX_DATA_RETRIES), str(now.date()), json.dumps(error.gaps),
              f"{error} · {note}", job, retries)).rowcount
    return changed == 1


def tape_gaps(study):
    gaps = {}
    for phase in PHASES:
        sample = study["execution"][phase]
        if cross_enrollment.incomplete_tape(sample):
            gaps[phase] = {key: sample.get(key) for key in ("openingGaps", "actionErrors", "unresolved")}
            for leg in ("strategy", "control"):
                gaps[phase][leg] = {k: sample.get(leg, {}).get(k)
                                    for k in ("staleMarks", "unresolvedActionDays", "missingRaw")}
    return gaps


def verify_parent_ledger(old, new, phase):
    """Exact comparison shared by daily and first-five-minute historical trials."""
    if (old["strategy"] != new["control"] or old["orders"] != new["controlOrders"]
            or old["indexCurve"] != new["indexCurve"]
            or [(d, m) for d, m, _ in old["curve"]] != [(d, c) for d, _, c in new["curve"]]):
        raise ValueError(f"{phase} 原主策略委托、净值或交易归因未复现，拒绝跨口径比较")


def verify_comparison(parent, study):
    """Do not review or publish a child if the original orders or evidence drifted."""
    before, after = (row["selection"]["sessions"] for row in (parent, study))
    cross_mechanism_study.verify_inputs(before, after)
    for day, saved in before.items():
        if saved.get("weights") != after[day].get("control"):
            raise ValueError(f"{day} 原主策略目标权重未复现，停止比较")
    gaps = tape_gaps(study)
    if gaps:
        raise IncompleteRevision(gaps)
    legacy = (parent.get("validation", {}).get("mechanism") == "migration"
              and not parent["validation"].get("flowSnapshot") and study.get("validation", {}).get("legacyMigration"))
    for phase in PHASES:
        old, new = (row["execution"][phase] for row in (parent, study))
        verify_parent_ledger(old, new, phase)
        differences = cross_flow_snapshot.check_review(old["tradeReview"], new["controlReview"], legacy=legacy)
        if differences:
            study["validation"].setdefault("adjustedReviewChanges", {})[phase] = differences


def replay(panel, candidate, runtime, baseline, request, selection, *, parent):
    if baseline is None:
        raise ValueError("五分钟迭代必须使用独立的原主策略")
    end = request["researchDate"]
    cross_mechanism_study.verify_dates(panel, candidate, end)
    terms = request["mechanismRevision"]
    return cross_mechanism_study.evaluate(panel, candidate, runtime, request["capital"], selection,
                                          terms["mechanism"], end, request["fillRaw"], baseline=baseline, parent=parent)


def audit(parent, row, request):
    verify_comparison(parent, row)
    cross_hypothesis.attach(request, row)
    comparison = {}
    for phase in PHASES:
        sample = row["execution"][phase]
        main, control = sample["strategy"], sample["control"]
        comparison[phase] = dict(net=main["net"] - control["net"], fees=money(main["fees"] - control["fees"]),
                                 drawdown=main["maximumDrawdown"] - control["maximumDrawdown"],
                                 changed=row[phase]["distinctDecisions"])
    row["validation"]["revision"] = dict(
        job=request["dynamicParent"]["job"], kind=request["revisionTrigger"]["kind"],
        evidence=request["dynamicParent"]["diagnosis"], comparison=comparison,
        hypothesis=request["direction"]["hypothesis"], falsifier=request["direction"]["falsifier"],
    )
