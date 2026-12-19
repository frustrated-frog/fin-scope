"""Admission for paired daily paper accounts. A tier never changes the order engine."""
from enum import StrEnum
from math import isfinite

from .cross_effect import untested_reason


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
