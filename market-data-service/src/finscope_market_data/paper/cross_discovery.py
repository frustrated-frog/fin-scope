"""Fresh ideas in the existing daily research slot. No change to a frozen parent or its accounts."""

import ast
import json
from datetime import datetime

from . import cross_effect, cross_enrollment, cross_hypothesis
from . import cross_phenomena as observations
from .cross_experiment_archive import digest
from .engine import SHANGHAI

VERSION = "LOCAL_DISCOVERY_V1"
METRIC = "NET"
CRITERION = "同本金、同股票池和撮合规则，两组均有成交且成交不同。留出段主策略扣费净额未超过对照则未达目标。"
GUIDE = """
本轮是全市场新机制研究。只从提供的本地线索中选一条，按其 id 和 mechanism 原样填写 sourceId、mechanism。
pool 固定 MARKET_DAILY，baseVersion 固定为 0。不要延续旧版本，不要使用旧成交的证券代码筛选。
说明可检验的经济解释，独立设计择股、持有、退出及仓位，写出唯一对照差别和失败反例。
观察数据均早于本次回测起点，不能作为可实现收益；历史回测日期可能在其他研究中用过。
以主策略和对照实际成交后的扣费净额差为预设检验。选择虚拟本金并说明整手、持股数量及费用依据。
只有资金流方向可用 prior_flows，历史流量来自事后重建，缺行情或流量须保留缺口。
"""
AUTHOR = """
本轮是独立新策略。围绕 source 的实际证据使用规定输入，勿按证券代码或历史日期特判。
通过 ctx["control"] 切换唯一对照差别。使用字面量下标或 get 读取该标记与 source.inputs 中的行字段。
对照和主策略均须完整可运行。证伪条件以相同本金的留出段扣费净额差为准，说明一个会失败的场景。
历史观察没有扣费收益预测含义，不能假设一定有交易。不可调用 revision_check 或依赖父版输入。
"""


def due(db, cutoff):
    rows = db.execute(
        """
        SELECT json_type(request,'$.dynamicParent')='object' OR coalesce(request->>'$.direction.baseVersion',0)>0
        FROM paper_job
        WHERE auto_key GLOB 'daily-python:????-??-??' AND state='DONE'
          AND json_type(request,'$.personalStudy') IS NULL AND request->>'$.dailyPython'=1
          AND request->>'$.researchDate'<? AND created<?
        ORDER BY id DESC LIMIT 2
    """,
        (cutoff.date().isoformat(), cutoff.isoformat()),
    ).fetchall()
    return len(rows) == 2 and all(row[0] for row in rows)


def previous(db, cutoff):
    records = db.execute(
        """
        SELECT request->>'$.programs[0].code',request->>'$.discoveryPlan.source'
        FROM paper_job WHERE created<? AND request->>'$.researchDate'<?
          AND request->>'$.direction.pool'='MARKET_DAILY'
          AND json_type(request,'$.personalStudy') IS NULL AND json_type(request,'$.programs[0].code')='text'
        ORDER BY id DESC LIMIT 80
    """,
        (cutoff.isoformat(), cutoff.date().isoformat()),
    )
    programs, latest = set(), None
    for code, source in records:
        if not latest:
            latest = source
        try:
            programs.add(digest(cross_effect.signature(code)))
        except (SyntaxError, RecursionError):
            continue
    return sorted(programs), latest


def propose(jobs, request, cutoff, available, invoke, direction_type):
    pool = available.get("MARKET_DAILY")
    if (
        not pool
        or request.get("personalStudy")
        or request.get("researchOnly")
        or not request.get("dailyPython")
        or request.get("dynamicParent")
        or request.get("direction")
        or cutoff.tzinfo is None
    ):
        return None
    with jobs.lab.db() as db:
        jobs.schema(db)
        if not due(db, cutoff):
            return None
        programs, last = previous(db, cutoff)
        cards = observations.discover(db, jobs.lab.path.parent, cutoff, pool["start"])
    if not cards:
        return None
    choices = [c for c in cards if c["id"] != last] or cards
    prompt = GUIDE + json.dumps({"criterion": CRITERION, "window": pool, "sources": choices}, ensure_ascii=False)
    for attempt in range(2):
        direction = invoke(direction_type, prompt)
        source = next(
            (c for c in choices if c["id"] == direction.sourceId and c["mechanism"] == direction.mechanism), None
        )
        if source and not direction.baseVersion and direction.pool == "MARKET_DAILY":
            break
        if attempt:
            raise ValueError("新策略须引用已提供的线索及对应机制，使用全市场且不挂靠旧版本")
        prompt += "\n请纠正来源和机制，严格选择提供的一对 id 和 mechanism，不得指定已有策略。"
    plan = {
        "version": VERSION,
        "source": source["id"],
        "evidence": digest(source),
        "metric": METRIC,
        "criterion": CRITERION,
        "offered": choices,
        "priorPrograms": programs,
        "chosenAt": datetime.now(SHANGHAI).isoformat(),
    }
    return {
        **request,
        "crossSection": True,
        "dynamicUniverse": True,
        "portfolioAware": True,
        "researchStart": pool["start"],
        "feedbackThrough": cutoff.isoformat(),
        "origin": "每日 Astra · 全市场新机制发现",
        "researchSource": source,
        "funding": direction.funding.terms(),
        "capital": direction.funding.selected(),
        "direction": direction.model_dump(),
        "discoveryPlan": plan,
        "fillRaw": source["id"] == observations.FLOWS,
    }


def input_contract(request):
    if request["discoveryPlan"]["source"] != observations.FLOWS:
        return AUTHOR
    from .cross_mechanisms import programs

    screen = programs()["inflow"].screen.model_dump(mode="json")
    return (
        AUTHOR
        + """
使用 DAILY 和固定成交额初筛。prior_flows 是每只股票信号日之前连续三个交易日的净流入，按日期升序，缺失为 None。
只用当日收盘前可知的数值，不得把信号日或次日净流入当作输入。次日首根五分钟整手撮合。
初筛由系统固定为 """
        + json.dumps(screen, ensure_ascii=False)
    )


def problem(candidate, request):
    try:
        signature = digest(cross_effect.signature(candidate.code))
        keys = set()
        for node in ast.walk(ast.parse(candidate.code)):
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
                owner, key = node.value, node.slice
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
            ):
                owner, key = node.func.value, node.args[0]
            else:
                continue
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value == "control" and not (isinstance(owner, ast.Name) and owner.id == "ctx"):
                    continue
                keys.add(key.value)
    except (SyntaxError, RecursionError):
        return "策略语法无效"
    if signature in request["discoveryPlan"]["priorPrograms"]:
        return "源码重复了已有策略，需独立设计"
    missing = {"control", *request["researchSource"]["inputs"]} - keys
    if missing:
        return "缺少实际读取的字段 " + ", ".join(sorted(missing))
    unavailable = cross_effect.unavailable(candidate.code, request)
    if unavailable or ("prior_flows" in keys and not is_flow(request)):
        return "使用了本轮没有的输入 " + ", ".join(unavailable or ["prior_flows"])
    return None


def is_flow(request):
    return (request.get("discoveryPlan") or {}).get("source") == observations.FLOWS


def validate(request, candidate):
    plan = request["discoveryPlan"]
    source = request["researchSource"]
    direction = request["direction"]
    if (
        plan["version"] != VERSION
        or plan["source"] != source["id"]
        or source not in plan["offered"]
        or source["id"] != direction["sourceId"]
        or source["mechanism"] != direction["mechanism"]
        or plan["evidence"] != digest(source)
        or plan["metric"] != METRIC
        or plan["criterion"] != CRITERION
        or not source["start"] <= source["end"] < request["researchStart"] <= str(candidate.start)
        or request.get("dynamicParent")
        or request.get("personalStudy")
        or direction["baseVersion"]
        or direction["pool"] != "MARKET_DAILY"
        or not request.get("dynamicUniverse")
        or request.get("researchOnly")
        or not request.get("portfolioAware")
        or request["capital"] != request["funding"]["amount"]
        or bool(request.get("fillRaw")) != is_flow(request)
    ):
        raise ValueError("新策略的依据、范围、资金或检验条件与冻结记录不符")
    issue = problem(candidate, request)
    if issue:
        raise ValueError(issue)
    if is_flow(request):
        from .cross_mechanisms import programs

        if (
            candidate.cadence != "DAILY"
            or candidate.screen.model_dump() != programs()["inflow"].screen.model_dump()
        ):
            raise ValueError("资金流发现只支持冻结的日频成交额初筛")


def scope(request):
    return {
        k: v
        for k, v in request.items()
        if k
        in (
            "direction",
            "researchSource",
            "capital",
            "funding",
            "researchStart",
            "researchCutoff",
            "researchDate",
            "dynamicUniverse",
            "portfolioAware",
            "fillRaw",
            "programs",
            "discoveryPlan",
        )
    }


def freeze(request):
    request["discoveryLock"] = {"digest": digest(scope(request)), "frozenAt": datetime.now(SHANGHAI).isoformat()}


def verify(request, candidate):
    validate(request, candidate)
    if request["discoveryLock"]["digest"] != digest(scope(request)):
        raise ValueError("新策略冻结后方案或源码发生变化")


def public(request):
    plan = request["discoveryPlan"]
    lock = request.get("discoveryLock", {})
    return {
        "source": request["researchSource"],
        "alternatives": [c["title"] for c in plan["offered"] if c["id"] != plan["source"]],
        "criterion": plan["criterion"],
        "capital": request["capital"],
        **{key: request["direction"][key] for key in ("hypothesis", "comparison", "falsifier")},
        "chosenAt": plan["chosenAt"],
        "frozenAt": lock.get("frozenAt"),
        "fingerprint": lock.get("digest", "")[:12],
    }


def attach(request, row):
    source = request["researchSource"]
    lock = request["discoveryLock"]
    report = {
        "source": source,
        "metric": METRIC,
        "criterion": CRITERION,
        "frozenAt": lock["frozenAt"],
        "fingerprint": lock["digest"][:12],
    }
    execution = row.get("dailyExecution") or row["execution"]
    for phase in cross_effect.PHASES:
        sample = execution[phase]
        if any(sample["start"] <= d <= sample["end"] for d in execution.get("unavailableDates", {})) or (
            row.get("validation") and cross_enrollment.incomplete_tape(sample)
        ):
            report[phase] = {"reason": "行情、估值或权益资料不完整"}
        elif not all(sample[k].get("fills") for k in ("strategy", "control")):
            report[phase] = {"reason": "两组均须有实际成交"}
        else:
            report[phase] = cross_hypothesis.evaluate(sample, METRIC, request["capital"], None)
    row["discoveryTest"] = report
