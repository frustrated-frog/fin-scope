"""Seal one development-only experiment per registered market-wide candidate."""

import json
from datetime import datetime
from inspect import getsource

from ..risk_factors import BENCHMARK
from . import (
    cross_candidates,
    cross_decay_feedback,
    cross_mechanism_study,
    cross_mechanisms,
    cross_revision,
    engine,
)
from . import cross_experiment_archive as archive
from . import cross_position_ledger as ledger
from .alpha_daily import get
from .cross_daily_execution import PARTICIPATION
from .cross_protocol import DynamicProgram

PROTOCOL = "diagnosis-trials-v1"
WINDOW = 20
DAILY = "TDX_DAILY_OPEN_TARGET_V2"
LABEL = {"buy": "入场确认", "carry": "续持成本", "sell": "转弱退出"}


def _buy(ctx, code, held):
    if held is not None:
        return False
    change = ctx["rows"].get(code, {}).get("return_1")
    return None if change is None else change <= 0


def _carry(ctx, code, held):
    if held is None or held["stale"]:
        return False
    price, cost = held.get("price"), held.get("averageCost")
    return None if not price or not cost else price < cost


def _sell(ctx, code, held):
    if held is None or held["stale"]:
        return False
    change = ctx["rows"].get(code, {}).get("return_1")
    return None if change is None else change < 0


def child_program(original, lead):
    """Append a position veto to the unchanged, three-slot candidate. Do not rescore or refill."""
    stage = lead["stage"]
    predicate = {"buy": _buy, "carry": _carry, "sell": _sell}[stage]
    applies = "held is None" if stage == "buy" else 'held is not None and not held["stale"]'
    script = original["code"] + "\n\n_frozen_decide = decide\n\n" + getsource(predicate)
    script += f"""

def decide(ctx):
    result = _frozen_decide(ctx)
    keep = []
    for code in result["ranked"]:
        held = ctx["positionDetails"].get(code)
        if {applies}:
            if revision_check(code, {predicate.__name__}(ctx, code, held)):
                continue
        keep.append(code)
    return dict(result, ranked=keep)
"""
    return DynamicProgram.model_validate(
        {
            **original,
            "name": original["name"] + " · " + LABEL[stage],
            "code": script,
            "hypothesis": lead["hypothesis"],
            "adaptation": lead["change"],
            "controlDescription": "独立运行原主策略，使用相同的初筛、容量、本金和撮合规则。",
            "falsifier": lead["falsifier"],
        }
    ).model_dump(mode="json")


def terms(method):
    return {
        "method": method,
        "commission": engine.COMMISSION_RATE,
        "minimum": engine.MIN_COMMISSION,
        "sellTax": engine.SELL_TAX,
        "slippage": engine.SLIPPAGE,
        "dailyParticipation": PARTICIPATION if method == DAILY else None,
    }


def parent(db, job):
    record = db.execute(
        """
        SELECT j.request, w.result, j.created FROM paper_job j JOIN paper_walk_result w ON w.job = j.id
        WHERE j.id = ? AND j.state = 'DONE' AND j.auto_key GLOB 'daily-candidate:*'
    """,
        (job,),
    ).fetchone()
    if not record:
        raise ValueError("需要已归档的全市场候选原版")
    request, result = map(json.loads, record[:2])
    if (
        "personalStudy" in request
        or request.get("revisionTrigger")
        or request.get("dynamicParent")
        or not request.get("portfolioAware")
        or request.get("direction", {}).get("pool") != "MARKET_DAILY"
        or len(request.get("programs", [])) != 1
        or len(result.get("studies", {})) != 1
        or not result.get("image")
        or result["asOf"] != request["researchDate"]
    ):
        raise ValueError("只支持单一全市场日频持仓原版")
    program = request["programs"][0]
    family = program["family"]
    study = result["studies"][family]
    key = request["researchSource"]["id"]
    daily = "dailyExecution" in study
    template = (cross_candidates.candidates() if daily else cross_mechanisms.programs()).get(key)
    execution = study["dailyExecution" if daily else "execution"]
    versions = study.get("versions", [])
    if (
        not template
        or program != template.model_dump(mode="json")
        or program["cadence"] != "DAILY"
        or program["start"] != request["researchStart"]
        or not study.get("portfolioAware")
        or study.get("error")
        or study.get("revisionOf")
        or study["selection"]["mode"] != "MARKET_DAILY"
        or request["capital"] != study["funding"]["amount"]
        or request["funding"] != study["funding"]
        or len(versions) != 2
        or {v["control"] for v in versions} != {True, False}
        or any(v["capital"] != request["capital"] for v in versions)
        or execution["method"] != (DAILY if daily else cross_mechanism_study.METHOD)
        or (not daily and not cross_revision.parent_record(db, job))
    ):
        raise ValueError("原策略、初筛、撮合或配对账户与标准候选不一致")
    identity = {
        "protocol": PROTOCOL,
        "parent": job,
        "family": family,
        "source": "daily" if daily else "minute",
        "image": result["image"],
        "input": archive.digest([request, result, record[2]]),
    }
    study["_recordedAt"] = record[2]
    return identity, request, study


class DevelopmentInputs:
    """A local copy of the two inputs not covered by the parent job digest."""

    def __init__(self, lab, prior, cutoff, saved):
        identity, _, study = prior
        daily = identity["source"] == "daily"
        sample = study["dailyExecution" if daily else "execution"]["development"]
        self.path = lab.path
        self.interval = (sample["start"], sample["end"], cutoff)
        if saved:
            self.values = saved["result"]
            return
        marks = sample.get("positionLedger")
        if marks is None:
            path = ledger.archive_path(
                lab.path.parent, identity["parent"], identity["family"], "development", sample
            )
            if not path.is_file() or path.stat().st_mtime > cutoff.timestamp():
                raise ValueError("冻结前缺少可核验的开发段持仓账本")
            marks = get(path)
        if not marks or not lab.index_store:
            raise ValueError("缺少开发段持仓或指数资料")
        prices = lab.index_store.research_prices({BENCHMARK}, sample["start"], sample["end"], as_of=cutoff)
        self.values = {"positions": marks, "benchmark": prices.get(BENCHMARK, {})}

    def research_prices(self, symbols, first, last, *, as_of):
        if symbols != {BENCHMARK} or (first, last, as_of) != self.interval:
            raise ValueError("冻结资料只允许复核同一开发段的沪深 300")
        return {BENCHMARK: self.values["benchmark"]}


def proposal(lab, prior, cutoff, evidence):
    identity, request, study = prior
    is_daily = identity["source"] == "daily"
    execution = study["dailyExecution" if is_daily else "execution"]
    if (
        cutoff.tzinfo is None
        or datetime.fromisoformat(study["_recordedAt"]) >= cutoff
        or request["researchDate"] >= cutoff.astimezone(engine.SHANGHAI).date().isoformat()
    ):
        raise ValueError("原研究尚未在冻结时点之前完成")
    inputs = DevelopmentInputs(lab, prior, cutoff, evidence)
    observations = cross_decay_feedback.development(
        inputs,
        identity["parent"],
        identity["family"],
        {**execution["development"], "positionLedger": inputs.values["positions"]},
        request["capital"],
        cutoff,
        execution.get("unavailableDates", {}),
        signal=study["development"],
        source="日线" if is_daily else "五分钟",
    )
    if not observations or "diagnosis" not in observations[0]:
        raise ValueError("缺少通过独立核验的开发段假设")
    basis = observations[0]
    lead = basis["diagnosis"]
    original = request["programs"][0]
    plan = {
        "parent": identity["parent"],
        "comparator": "PARENT",
        "basis": basis,
        "metric": lead["metric"],
        "change": lead["change"],
        "counterexample": lead["counterexample"],
        "frozenAt": cutoff.isoformat(),
    }
    return {
        "plan": plan,
        "candidate": child_program(original, lead),
        "terms": terms(execution["method"]),
        "original": archive.digest(original),
        "capital": request["capital"],
        "through": request["researchDate"],
        "window": WINDOW,
        "criterion": "首次共同收盘为起点，连续20个后续交易日，两组有成交、规则触发且实际成交不同，比较扣费净额。",
    }, inputs.values


def folder(root, job):
    return root / PROTOCOL / str(job)


def seal(lab, prior, cutoff):
    identity = prior[0]
    path = folder(lab.path.parent, identity["parent"]) / "plan.json"
    saved = archive.read(path, identity)
    when = datetime.fromisoformat(saved["createdAt"]) if saved else cutoff
    if cutoff.tzinfo is None or when.tzinfo is None or when > cutoff:
        raise ValueError("冻结时点变化，拒绝重选假设")
    inputs_path = path.with_name("development.json")
    inputs = archive.read(inputs_path, {"plan": saved["digest"]}) if saved else None
    proposed, values = proposal(lab, prior, when, inputs)
    if not saved:
        saved = archive.publish(path, identity, cutoff, proposed)
    if saved["result"] != proposed:
        raise ValueError("冻结时点、时点证据或执行条款已变化，拒绝重选假设")
    # Earlier plans keep their original digest. A later archive must reproduce the exact frozen proposal.
    if not inputs:
        archive.publish(inputs_path, {"plan": saved["digest"]}, cutoff, values)
    return saved
