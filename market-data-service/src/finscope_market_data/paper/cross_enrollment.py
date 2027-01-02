"""Admission for paired daily paper accounts. A tier never changes the order engine."""
from enum import StrEnum
from math import isfinite

from .cross_effect import untested_reason

BLOCK_DAYS = 20
MIN_BLOCKS = 3


class PaperTier(StrEnum):
    CORE = "CORE"
    EXPLORATORY = "EXPLORATORY"


def finite(value):
    return type(value) in (float, int) and isfinite(value)


def incomplete_tape(sample):
    return (any(sample.get(key) != empty for key, empty in
                (("openingGaps", {}), ("actionErrors", {}), ("unresolved", [])))
            or any(sample.get(leg, {}).get(key) != 0 for leg in ("strategy", "control")
                   for key in ("staleMarks", "unresolvedActionDays", "missingRaw")))


def assess(study):
    """Only performance shortfalls can move a valid comparison into exploration."""
    if reason := untested_reason(study):
        return None, [reason]
    execution = study.get("dailyExecution") or {}
    if study.get("validation"):
        execution = study.get("execution") or {}
        if any(incomplete_tape(execution.get(part, {})) for part in ("development", "holdout")):
            return None, ["五分钟行情、估值或权益不完整"]
    if execution.get("unavailableDates"):
        return None, ["日线开盘行情不完整"]
    if study.get("error") or study.get("replicatesControl"):
        return None, ["研究未完成或与对照重复"]
    missing, shortfalls = [], []
    for phase, label in (("development", "开发期"), ("holdout", "留出期")):
        sample = execution.get(phase) or {}
        main, control = sample.get("strategy") or {}, sample.get("control") or {}
        if any(not finite(leg.get("fills")) or leg["fills"] <= 0 or not finite(leg.get("net"))
               or any(leg.get(key) != 0 for key in ("staleMarks", "unresolvedActionDays", "missingRaw"))
               for leg in (main, control)):
            missing.append(label + "缺少成交或估值、权益不完整")
            continue
        if not study.get(phase, {}).get("distinctDecisions"):
            missing.append(label + "无有效决策差异")
        if main["net"] <= 0 or main["net"] <= control["net"]:
            shortfalls.append(label + "未取得正收益并领先对照")
        if phase == "holdout":
            if not finite(sample.get("benchmark")):
                missing.append("留出期基准不完整")
            elif main["net"] <= sample["benchmark"]:
                shortfalls.append("留出期未跑赢沪深300")
        if study.get("revisionOf"):
            if not all(finite(leg.get("maximumDrawdown")) for leg in (main, control)):
                missing.append(label + "缺少回撤对照")
            elif main["maximumDrawdown"] > control["maximumDrawdown"]:
                shortfalls.append(label + "较原版回撤扩大")
    if missing:
        return None, missing
    return (PaperTier.EXPLORATORY if shortfalls else PaperTier.CORE), shortfalls


def stability(study):
    """Independent daily intake only. Score contiguous blocks without resetting either book."""
    from .cross_mechanism_study import validation_blocks

    tier, reasons = assess(study)
    sample = (study.get("dailyExecution") or study.get("execution") or {}).get("holdout") or {}
    curve = sample.get("curve") or []
    index = sample.get("indexCurve") or {}
    report = dict(eligible=False, days=sample.get("days"), blocks=[], wins=0, reasons=reasons)
    if not tier:
        return report
    if (len(curve) != sample.get("days") or not curve or curve[0][0] != sample.get("start")
            or curve[-1][0] != sample.get("end")
            or any(not finite(x) or x <= 0 for d, a, b in curve for x in (a, b, index.get(d)))):
        reasons.append("留出期净值或基准序列不完整")
        return report
    blocks = [b for b in validation_blocks(sample, BLOCK_DAYS) if b["days"] == BLOCK_DAYS]
    wins = sum(b["net"] > max(0, b["control"], b["benchmark"]) for b in blocks)
    if len(blocks) < MIN_BLOCKS:
        reasons.append(f"留出期不足 {MIN_BLOCKS * BLOCK_DAYS} 个交易日")
    elif wins * 2 <= len(blocks):
        reasons.append("过半的完整分段须盈利并同时跑赢对照和沪深300")
    report.update(blocks=blocks, wins=wins, eligible=not reasons)
    return report


def bind_pair(db, job, family, tier, versions):
    """Keep labels outside frozen version inputs, including for already active pairs."""
    if len(versions) != 2 or {leg.get("control") for leg in versions} != {False, True}:
        raise ValueError("需要主策略和对照两个独立账户")
    for leg in versions:
        fingerprint = f"cross-section:{job}:{family}:{leg['capital']}" + (":control" if leg["control"] else "")
        saved = db.execute("""SELECT v.fingerprint,t.job,t.tier,t.control FROM paper_version v
            JOIN paper_account a ON a.id=v.id LEFT JOIN paper_simulation_tier t ON t.version=v.id
            WHERE v.id=?""", (leg["id"],)).fetchone()
        if not saved or saved["fingerprint"] != fingerprint:
            raise ValueError("账户与归档策略不匹配")
        if saved["job"] is not None:
            if (saved["job"], saved["tier"], saved["control"]) != (job, tier, leg["control"]):
                raise ValueError("已有账户分组与归档不一致")
            continue
        db.execute("INSERT INTO paper_simulation_tier(version,job,family,tier,control) VALUES(?,?,?,?,?)",
                   (leg["id"], job, family, tier, leg["control"]))
