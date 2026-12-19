"""Explicit, retrospective full-market desk comparison. Does not run a strategy or write the ledger."""

from datetime import datetime

from ..research_panel import stock_key
from . import cross_cash_replay, cross_diagnosis
from . import cross_decay as decay
from . import cross_decay_evidence as evidence
from . import cross_decay_recheck as recheck
from . import cross_environment as env
from . import cross_regime_report as regimes
from .cross_execution import ArchivedTape
from .cross_mix_report import catalog
from .engine import SHANGHAI

PHASES = ("development", "holdout")


def entry_study(store, rows, cutoff):
    keys = {stock_key(s["code"]) for r in rows for s in r["stocks"] if s["new"]} - {None}
    try:
        quotes = store.research_prices(keys, rows[0]["signal"], rows[-1]["day"], as_of=cutoff) if keys else {}
    except (*decay.DATA_ERRORS, ValueError):
        # A missing auxiliary quote must not hide an independently verified account.
        quotes = {}
    return evidence.entries(rows, quotes)


def historical(lab, info, study, phase, cutoff, scope):
    execution = study["dailyExecution" if info["source"] == "daily" else "execution"]
    sample = execution[phase]
    root = lab.path.parent
    supplemental = None
    if recheck.pending(sample):
        try:
            sample, supplemental = recheck.reconcile(
                lab, info, sample, phase, scope, execution.get("unavailableDates", {}), cutoff
            )
        except decay.DATA_ERRORS:
            return {"reason": "公司权益待核，缺少配对持仓或本地权益档案"}
        except ValueError as error:
            counts = [sample[side]["unresolvedActionDays"] for side in regimes.SIDES]
            return {"reason": f"公司权益待核，原主策略 / 对照 {counts[0]} / {counts[1]} 次。{error}"}
    rows, index, rebuilt = decay.verified(
        root,
        lab.index_store,
        info,
        phase,
        sample,
        execution.get("unavailableDates", {}),
        cutoff,
        signal=study.get(phase),
    )
    result = decay.summarize(rows)
    return {
        **result,
        "benchmark": sample["benchmark"],
        "control": sample["control"]["net"],
        "excess": result["net"] - sample["benchmark"],
        "gap": result["net"] - sample["control"]["net"],
        "rows": rows,
        "rebuilt": rebuilt or supplemental is not None,
        "recheck": supplemental,
        "reconstructed": evidence.environments(root, rows, index, cutoff),
        "entries": entry_study(lab.index_store, rows, cutoff),
        "details": evidence.stage_details(rows),
    }


def compare(a, b):
    if "reason" in a or "reason" in b:
        return {"reason": "需要开发和留出两段都完成逐日核对"}
    if a["end"] >= b["base"]:
        return {"reason": "开发段与留出段重叠或顺序异常，暂停跨段比较"}
    rows = a["rows"], b["rows"]
    return {
        **decay.contrast(a, b),
        "regimes": {key: evidence.regime_change(*rows, key) for key in regimes.AXES},
        "sensitivity": evidence.sensitivity(*rows),
    }


def report(lab, query):
    from . import cross_diagnosis_desk

    job, family, source = query.researchJob, query.researchFamily, query.trialSource
    if (
        not job
        or not family
        or source not in ("daily", "minute")
        or query.second
        or query.partnerFamily
        or query.trialPhase == "development"
    ):
        raise ValueError("失效诊断需明确对比同一全市场研究的开发与留出段，使用原撮合方式")
    cutoff = datetime.now(SHANGHAI)
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        anchor = next(
            (
                (i, s)
                for i, s in catalog(db, job, None, source, pair_only=True)
                if i["job"] == job and i["family"] == family
            ),
            None,
        )
        scope = db.execute(
            "SELECT request->>'$.researchStart', request->>'$.researchDate' FROM paper_job WHERE id=?",
            (job,),
        ).fetchone()
        experiment = cross_diagnosis_desk.report(db, lab, job, family, source, cutoff) if anchor else None
    if not anchor:
        raise ValueError("请选择已完成的全市场日频持仓研究及其原撮合方式")
    result = {
        "job": job,
        "family": family,
        "source": source,
        "asOf": cutoff.isoformat(),
        "minimum": decay.MIN_DAYS,
        "minActive": decay.MIN_ACTIVE,
        "regimeMinimum": regimes.MIN_DAYS,
        "marketVersion": env.VERSION,
    }
    if experiment:
        result["experiment"] = experiment
    for phase in PHASES:
        try:
            result[phase] = historical(lab, *anchor, phase, cutoff, scope)
        except decay.DATA_ERRORS:
            result[phase] = {"reason": "缺少完整的整手账本、成交或沪深 300 开收盘资料"}
        except ValueError as error:
            result[phase] = {"reason": str(error)}
        if source == "daily" and "reason" in result[phase]:
            try:
                replay = cross_cash_replay.load(lab.path.parent, *anchor, phase, scope, cutoff)
            except (*decay.DATA_ERRORS, ValueError):
                replay = {"reason": "独立权益回放档案无法核验"}
            if replay:
                result[phase]["cashReplay"] = replay
    development = result["development"]
    if "rows" in development and not development["recheck"] and development["end"] < cutoff.date().isoformat():
        split = cross_diagnosis.split(development["rows"])
        if split and split[3]:
            result["diagnosis"] = split[3]
    result["comparison"] = compare(development, result["holdout"])
    return result
