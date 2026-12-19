"""Explicit, retrospective full-market desk comparison. Does not run a strategy or write the ledger."""

import json
import sqlite3
from datetime import datetime

from ..research_panel import stock_key
from ..risk_factors import BENCHMARK
from . import cross_decay as decay
from . import cross_decay_evidence as evidence
from . import cross_environment as env
from . import cross_position_ledger as ledger
from . import cross_regime_report as regimes
from .cross_execution import ArchivedTape
from .cross_mix_report import catalog
from .engine import SHANGHAI

PHASES = ("development", "holdout")
DATA_ERRORS = (
    OSError,
    sqlite3.Error,
    AttributeError,
    KeyError,
    IndexError,
    TypeError,
    ArithmeticError,
    json.JSONDecodeError,
)


def verified(root, store, info, phase, sample, unavailable, cutoff):
    """The only common input to retrospective diagnostics and development-only feedback."""
    execution = {phase: sample, "unavailableDates": unavailable}
    window = regimes.history(execution, phase, info["capital"])
    days, _, events, _, _ = window
    if days[-1] > cutoff.astimezone(SHANGHAI).date().isoformat():
        raise ValueError("区间结束日期晚于核对日期")
    marks, rebuilt = ledger.read(root, info["job"], info["family"], phase, sample, events[0])
    if store is None:
        raise ValueError("未连接沪深 300 开收盘资料")
    index = store.research_prices({BENCHMARK}, days[0], days[-1], as_of=cutoff).get(BENCHMARK, {})
    return decay.daily(window, marks, index), index, rebuilt


def entry_study(store, rows, cutoff):
    keys = {stock_key(s["code"]) for r in rows for s in r["stocks"] if s["new"]} - {None}
    try:
        quotes = store.research_prices(keys, rows[0]["signal"], rows[-1]["day"], as_of=cutoff) if keys else {}
    except (*DATA_ERRORS, ValueError):
        # A missing auxiliary quote must not hide an independently verified account.
        quotes = {}
    return evidence.entries(rows, quotes)


def historical(lab, info, study, phase, cutoff):
    execution = study["dailyExecution" if info["source"] == "daily" else "execution"]
    sample = execution[phase]
    raw = study.get(phase)
    if raw is not None and any(sample.get(k) != raw.get(k) for k in ("start", "end", "days")):
        raise ValueError("信号与整手撮合的区间不一致")
    root = lab.path.parent
    rows, index, rebuilt = verified(
        root, lab.index_store, info, phase, sample, execution.get("unavailableDates", {}), cutoff
    )
    result = decay.summarize(rows)
    return {
        **result,
        "benchmark": sample["benchmark"],
        "control": sample["control"]["net"],
        "excess": result["net"] - sample["benchmark"],
        "gap": result["net"] - sample["control"]["net"],
        "rows": rows,
        "rebuilt": rebuilt,
        "reconstructed": evidence.environments(root, rows, index, cutoff),
        "entries": entry_study(lab.index_store, rows, cutoff),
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
    for phase in PHASES:
        try:
            result[phase] = historical(lab, *anchor, phase, cutoff)
        except DATA_ERRORS:
            result[phase] = {"reason": "缺少完整的整手账本、成交或沪深 300 开收盘资料"}
        except ValueError as error:
            result[phase] = {"reason": str(error)}
    result["comparison"] = compare(result["development"], result["holdout"])
    return result
