"""Fresh ideas in the existing daily research slot. No change to a frozen parent or its accounts."""

import ast
import json
from datetime import datetime

from ..research_panel import valid_bar
from ..risk_factors import BENCHMARK
from . import cross_effect, cross_enrollment, cross_history_window, cross_hypothesis
from . import cross_phenomena as observations
from .cross_experiment_archive import digest
from .engine import SHANGHAI

VERSION = "LOCAL_DISCOVERY_V1"
METRIC = "NET"
INDUSTRY_FIELDS = {"industry", "cash_roa_ttm", "accruals_to_assets", "cash_conversion_ttm"}
CRITERION = "同本金、同股票池和撮合规则，两组均有成交且成交不同。留出段主策略扣费净额未超过对照则未达目标。"
GUIDE = """
本轮是全市场新机制研究。只从提供的线索中选一条，按其 id 和 mechanism 原样填写 sourceId、mechanism。
文献只提供待检验的方向，日期为发表年份。需按本地可用字段提出新规则，明确代理变量与原研究的区别。
pool 固定 MARKET_DAILY，baseVersion 固定为 0。不要延续旧版本，不要使用旧成交的证券代码筛选。
说明可检验的经济解释，独立设计择股、持有、退出及仓位，写出唯一对照差别和失败反例。
window 的开发和留出区间已按指数实际交易日切分，均独立从现金开始。不可另设日期、交易费用、整手或撮合假设。
只写机制和可执行规则。每天重新加载策略，不能依赖跨调用计数器。持仓期限可用持仓记录中的自然日数。
观察数据均早于本次回测起点，不能作为可实现收益；历史回测日期可能在其他研究中用过。
以主策略和对照实际成交后的扣费净额差为预设检验。选择虚拟本金并说明整手、持股数量及费用依据。
只有资金流方向可用 prior_flows，历史流量来自事后重建，缺行情或流量须保留缺口。
"""
AUTHOR = """
本轮是独立新策略。围绕 source 的实际证据使用规定输入，勿按证券代码或历史日期特判。
通过 ctx["control"] 切换唯一对照差别。使用字面量下标或 get 读取该标记与 source.inputs 中的行字段。
对照和主策略均须完整可运行。证伪条件以相同本金的留出段扣费净额差为准，说明一个会失败的场景。
历史观察没有扣费收益预测含义，不能假设一定有交易。不可调用 revision_check 或依赖父版输入。
每次调用 decide 都会重新执行模块。模块级只允许导入、函数和简单常量。不能用全局状态、默认参数或函数属性记住历史。
从 positionDetails 中的 holdingCalendarDays 等账户字段判断持有期限，勿假定策略只运行一次或预知哪天结束。
实际分段以提供的 window 和 holdoutDays 为准。和选题文字冲突时必须遵循系统分段与撮合，不得按样本长度写特例。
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


def window(days):
    if len(days) < 22:
        return None
    holdout = min(80, max(10, len(days) // 5))
    return cross_history_window.describe(days, holdout)


def check_window(request, days):
    locked = request["discoveryPlan"].get("window")
    expected = window(days)
    if request.get("dailyWindow") and len(days) >= cross_history_window.MINIMUM:
        expected = cross_history_window.describe(days, len(days) // 4)
    if locked and locked != expected:
        raise ValueError("研究交易日与选题时冻结的开发及留出区间不一致")


def industry_ready(root, start):
    from .alpha_daily import get

    history = get(root / "quant/industry-membership-history.json", [])
    covered = {code for row in history if row["available_on"] <= start for code in row["codes"]}
    return len(covered) >= cross_history_window.MIN_UNIVERSE


def independent_sources(db, root, cutoff, start, excluded=()):
    """Prefer the least recently tested mechanism. Never select by holdout returns."""
    cards = [c for c in observations.discover(db, root, cutoff, start)
             if c["id"] != observations.FLOWS and c["end"] < start and not set(excluded).intersection(c["inputs"])]
    cards.extend(observations.prior_methods(start))
    recent = db.execute("""
        SELECT request->>'$.direction.mechanism',max(id) FROM paper_job
        WHERE auto_key GLOB 'daily-python:*' AND created<? AND request->>'$.researchDate'<?
          AND json_type(request,'$.discoveryPlan')='object' AND json_type(request,'$.programs')='array'
        GROUP BY 1
    """, (cutoff.isoformat(), cutoff.date().isoformat()))
    used = dict(recent)
    oldest = min((used.get(c["mechanism"], 0) for c in cards), default=0)
    return [c for c in cards if used.get(c["mechanism"], 0) == oldest]


def propose(jobs, request, cutoff, available, invoke, choose_direction, windows=()):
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
        independent = request.get("independentDaily")
        if not independent and not due(db, cutoff):
            return None
        programs, last = previous(db, cutoff)
        extended = None
        excluded = []
        if independent:
            extended = windows[0] if windows else None
            start = (extended or pool)["start"]
            if not industry_ready(jobs.lab.path.parent, start):
                excluded = sorted(INDUSTRY_FIELDS)
            cards = independent_sources(db, jobs.lab.path.parent, cutoff, start, excluded)
        else:
            for candidate in windows:
                earlier = observations.discover(db, jobs.lab.path.parent, cutoff, candidate["start"])
                # A flow study requires a separate raw tape. Preserve rotation to a different source.
                cards = [c for c in earlier if c["id"] not in (observations.FLOWS, last) and c["end"] < candidate["start"]]
                if cards:
                    extended = candidate
                    break
            else:
                cards = observations.discover(db, jobs.lab.path.parent, cutoff, pool["start"])
    if not cards:
        return None
    end = request["researchDate"]
    periods = extended
    if not periods:
        prices = jobs.lab.index_store.research_prices({BENCHMARK}, pool["start"], end)
        periods = window(sorted(
            day for day, bar in prices.get(BENCHMARK, {}).items()
            if pool["start"] <= day <= end and valid_bar(bar, True)
        ))
    if not periods or periods["end"] != end or pool["end"] != end:
        return None
    choices = [c for c in cards if c["id"] != last] or cards
    prompt = GUIDE + json.dumps(
        {"criterion": CRITERION, "window": periods, "sources": choices, "unavailableInputs": excluded}, ensure_ascii=False
    )
    direction, source, check = choose_direction(
        invoke, prompt, choices, ("MARKET_DAILY",), {}, {}, discovery=True
    )
    plan = {
        "version": VERSION,
        "source": source["id"],
        "evidence": digest(source),
        "metric": METRIC,
        "criterion": CRITERION,
        "offered": choices,
        "window": periods,
        "priorPrograms": programs,
        "unavailableInputs": excluded,
        "chosenAt": datetime.now(SHANGHAI).isoformat(),
    }
    return {
        **request,
        "crossSection": True,
        "dynamicUniverse": True,
        "portfolioAware": True,
        "researchStart": extended["start"] if extended else pool["start"],
        **({"dailyWindow": extended} if extended else {}),
        "feedbackThrough": cutoff.isoformat(),
        "origin": "每日 Astra · 全市场新机制发现",
        "researchSource": source,
        "funding": direction.funding.terms(),
        "capital": direction.funding.selected(),
        "direction": direction.model_dump(),
        "directionCheck": check,
        "discoveryPlan": plan,
        "fillRaw": source["id"] == observations.FLOWS,
    }


def input_contract(request):
    if request["discoveryPlan"]["source"] != observations.FLOWS:
        if request["discoveryPlan"].get("unavailableInputs"):
            return AUTHOR + "区间起点缺少行业档案，不可使用行业相对排名或以下输入：" + "、".join(
                request["discoveryPlan"]["unavailableInputs"])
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


def state_issue(tree):
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef)):
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Expr)) and node.value is not None:
            try:
                value = ast.literal_eval(node.value)
                if not isinstance(value, (list, dict, set)):
                    hash(value)
                    continue
            except (TypeError, ValueError):
                pass
        return "使用了模块级状态或初始化逻辑。沙箱每次决策重新加载代码，无法跨日保存计数"
    for node in ast.walk(tree):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            return "使用了跨调用状态声明，需按当前账本判断"
        if (
            isinstance(node, ast.FunctionDef)
            and node.name == "decide"
            and (node.args.defaults or any(node.args.kw_defaults) or node.decorator_list)
        ):
            return "decide 须直接接收 ctx，不能用装饰器或默认参数保留状态"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "decide":
            return "不能用 decide 属性保留状态"
    return None


def archived_issue(request):
    if not request.get("discoveryPlan") or not request.get("programs"):
        return None
    try:
        return state_issue(ast.parse(request["programs"][0]["code"]))
    except (SyntaxError, RecursionError):
        return "无法复核原策略源码"


def problem(candidate, request):
    try:
        signature = digest(cross_effect.signature(candidate.code))
        keys = set()
        tree = ast.parse(candidate.code)
        if issue := state_issue(tree):
            return issue
        for node in ast.walk(tree):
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
    excluded = request["discoveryPlan"].get("unavailableInputs")
    if excluded:
        screen = candidate.screen
        fields = {screen.rankBy, *(x.field for x in screen.filters), *(x.field for x in screen.factors)}
        if screen.industryRelative or (fields | keys).intersection(excluded):
            return "依赖开发期起点未覆盖的行业资料，须取消行业筛选及相关输入"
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
    periods = plan.get("window")
    if periods and (periods["start"] != str(candidate.start) or periods["holdoutDays"] != candidate.holdoutDays):
        raise ValueError("程序与选题时冻结的交易区间不一致")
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
            "dailyWindow",
                "independentDaily",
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
        "executionIssue": archived_issue(request),
        "window": plan.get("window"),
    }


def annotate(row):
    """Explain unresolved evidence in the response, without changing a frozen result."""
    test = row.get("discoveryTest")
    if not test:
        return
    execution = row.get("dailyExecution") or row.get("execution") or {}
    for phase in cross_effect.PHASES:
        sample = execution.get(phase, {})
        issues = []
        for key, label in (
            ("unresolvedActionDays", "权益未核清"),
            ("staleMarks", "估值过期"),
            ("missingRaw", "缺少原始行情"),
        ):
            legs = [
                name for leg, name in (("strategy", "主策略"), ("control", "对照")) if sample.get(leg, {}).get(key)
            ]
            if legs:
                issues.append("和".join(legs) + label)
        if issues:
            test[phase] = {"reason": "，".join(issues)}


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
    annotate(row)
