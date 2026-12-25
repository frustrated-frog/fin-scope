"""Evidence for a managed daily revision. Strategy checks and observed differences are independent."""

import ast
import json
from datetime import date, datetime
from hashlib import sha256
from itertools import pairwise

from ..forecast.trading_calendar import consecutive_observed_sessions

PHASES = ("development", "holdout")
FEEDBACK = """
priorDevelopment 只含已完成迭代的开发段。PARENT 是独立运行的原主策略，INTERNAL 是同一代码的对照分支。
先检查 unavailableInputs 和 missing，缺字段时不能判为条件未触发。checked 为布尔判断次数，hits 为返回真次数。
说明以前的条件为何没改变目标、委托或成交，用本轮可见输入给出能区分新旧规则的场景。
无差异也要保留，禁止为增加交易或迎合留出结果放宽条件。
"""
PROBE = """
仅对本轮新增条件，用内置函数 revision_check(code, condition) 包裹实际分支判断，返回值等于原条件。
收盘主策略每个符合前置条件的证券最多调用一次，传入证券代码和布尔值，缺数据传 None，组合级传 "*"。
例如 if revision_check(code, None if momentum is None else momentum < 0): continue。
不得自定义该函数或单独上报与决策无关的信号。输入只允许使用契约中的字段。没有 rawHighs、upperLimits。
必须有可执行的布尔分支。不能把条件固定写成 None、True 或 False。缺少整个字段与个别样本缺值不同。
"""
INPUT_LIMITS = """
日频持仓策略可用当日初筛截面、实际持仓、成本及当前估值。初筛之外的持仓可能没有截面特征。
positionDetails 的 oldestLotDate 和 holdingCalendarDays 只表示最早剩余批次的买入日期和自然日龄。
没有逐批交易日龄、父版留席原因或父版实时目标。minimumHold 由组合构建执行，不能用自然日替代交易日。
新增条件必须在 decide(ctx) 的决策路径上。缺少所需观测时沿用原决策，不能提交等待补数的占位函数。
不提供从买入开盘起的个股和指数收益路径、昨日超额收益或跨日自定义状态。研究材料不能在决策时读取。
只提出能用已提供输入计算的条件。不得以价格对成本的收益替代相对指数收益。
"""
REVIEW = """
revisionEffect 分段列出新增条件检查、触发、目标差异和整手撮合结果。PARENT 对照独立运行的原主策略，
INTERNAL 仅对照同一代码的 control 分支。分别解释开发、留出两段最先缺少差异的位置。unknownDays 为缺报告，
missing 为数据不足，禁止据此推断从未触发。目标与成交差异按独立账本逐日比较，含历史持仓差异与补单，
不能归因到单个条件。两组成交相同时不宣称改进或证伪，不用留出段调整条件。
"""
CONTEXT = frozenset(
    (
        "day",
        "rows",
        "capital",
        "control",
        "positions",
        "positionDetails",
        "previousTargets",
        "equity",
        "cash",
        "fees",
        "realized",
        "dividendReceivable",
        "rawCloses",
    )
)


def supported(request):
    return (
        request.get("dynamicParent")
        and request.get("portfolioAware")
        and request.get("direction", {}).get("pool") == "MARKET_DAILY"
        and not request.get("mechanismRevision")
        and not request.get("personalStudy")
    )


def is_probe(node):
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "revision_check"
        and len(node.args) == 2
        and not node.keywords
    )


class _WithoutChecks(ast.NodeTransformer):
    """A measurement wrapper by itself is not an investment change."""

    def visit_Call(self, node):
        return self.visit(node.args[1]) if is_probe(node) else self.generic_visit(node)


def signature(code):
    return ast.dump(_WithoutChecks().visit(ast.parse(code)))


def unavailable(code, request):
    """Only direct literal reads from ctx are decidable without executing arbitrary source."""
    available = set(CONTEXT)
    if request.get("dailyTiming"):
        available.update(("marketClose", "holdingTiming"))
    if request.get("dailyQuality"):
        available.add("entryQuality")
    cycle = request.get("dailyCycle")
    if cycle in ("DURABLE", "FAIR_GROWTH"):
        available.add("earningsHistory")
    if cycle == "FAIR_GROWTH":
        available.add("peerValuation")
    if cycle == "REENTRY":
        available.add("recentExits")
    keys = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            obj, key = node.value, node.slice
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and node.args
        ):
            obj, key = node.func.value, node.args[0]
        else:
            continue
        if (
            isinstance(obj, ast.Name)
            and obj.id == "ctx"
            and isinstance(key, ast.Constant)
            and isinstance(key.value, str)
        ):
            keys.add(key.value)
    return sorted(keys - available)


def _body_nodes(function):
    """Keep nested functions separate and skip statements after an unconditional exit."""
    for statement in function.body:
        pending = [statement]
        while pending:
            node = pending.pop()
            if not isinstance(node, ast.FunctionDef):
                yield node
                pending.extend(ast.iter_child_nodes(node))
        if isinstance(statement, (ast.Return, ast.Raise)):
            break


def _decision_nodes(tree):
    """Conservatively include referenced helpers, including callbacks passed by name."""
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    if not functions:
        return list(ast.walk(tree))  # Standalone condition snippets.
    entry = functions.get("decide")
    if entry is None:
        return []
    nodes = list(_body_nodes(entry))
    if not any(
        isinstance(node, ast.Return)
        and node.value is not None
        and not (isinstance(node.value, ast.Constant) and node.value.value is None)
        for node in nodes
    ):
        return []
    helpers = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node is not entry:
            helpers.setdefault(node.name, []).append(node)
    # Expand each helper at most once, including mutually recursive functions.
    pending = nodes.copy()
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            for helper in helpers.pop(node.id, ()):
                body = list(_body_nodes(helper))
                nodes.extend(body)
                pending.extend(body)
    return nodes


def probe_problem(code, request):
    """Reject demonstrably inert checks before any development or holdout observations are used."""
    missing = unavailable(code, request)
    if missing:
        return "引用了不可用的 ctx 字段 " + "、".join(missing)
    tree = ast.parse(code)
    nodes = _decision_nodes(tree)
    if not nodes:
        return "缺少可返回组合的 decide(ctx) 决策路径，不能只返回 None 或抛出异常"
    probes = [node for node in nodes if is_probe(node)]
    if not probes:
        return "未记录新增条件的触发情况，须在 decide(ctx) 实际引用的分支中使用 revision_check"
    ignored = {node.value for node in nodes if isinstance(node, ast.Expr)}
    for node in probes:
        if node in ignored:
            continue
        condition = node.args[1]
        if (
            isinstance(condition, ast.IfExp)
            and isinstance(condition.body, ast.Constant)
            and isinstance(condition.orelse, ast.Constant)
            and condition.body.value is condition.orelse.value
        ):
            continue
        if any(isinstance(part, ast.Name) for part in ast.walk(condition)):
            return None
    return "revision_check 只有固定条件或未使用其返回值，无法检验新增规则"


def untested_reason(study):
    """Keep an unobservable change distinct from a genuine negative or sparse sample."""
    effect = study.get("revisionEffect")
    if not effect:
        return None
    phases = [effect.get(key, {}) for key in PHASES]
    if any(phase.get("checked") for phase in phases):
        return None
    if effect.get("unavailableInputs") or any(phase.get("missing") for phase in phases):
        return "新增条件缺少可用输入，没有一次有效判断，不能评价规则效果"
    if any(phase.get("unknownDays") for phase in phases):
        return "新增条件缺少有效检查记录，不能评价规则效果"
    return None


def differences(sample):
    from .cross_trial_report import order_differences

    orders, trades = set(), set()

    def fills(events):
        return [(o["quantity"], o["price"], o["fee"]) for o in events if o["action"] == "成交"]

    for diff in order_differences(sample):
        orders.add(diff["day"])
        if fills(diff["strategy"]) != fills(diff["control"]):
            trades.add(diff["day"])
    return orders, trades


def diagnosis(stats, missing):
    if stats["fillDays"]:
        return "实际成交有差异"
    if stats["targetDays"]:
        return "目标有差异，成交相同"
    if stats["orderDays"]:
        return "委托有差异，成交相同"
    if not stats["decisionDays"]:
        return "没有可核对次日开盘的决策"
    if missing:
        return "策略读取了未提供的字段，触发情况无法验证"
    if stats["hitDays"]:
        return "条件已触发，目标相同"
    if stats["unknownDays"]:
        return "缺少有效触发记录"
    if stats["missing"] and not stats["checked"]:
        return "每次检查都遇到输入缺失，无法判断是否触发"
    if stats["missing"]:
        return "部分条件输入缺失，已知样本未触发"
    if not stats["checked"]:
        return "未记录到符合前置条件的样本"
    return "已检查，条件未触发"


def phase_report(sample, execution, checks, missing):
    dates = [p[0] for p in execution["curve"]]
    next_day = {
        d: e
        for d, e in pairwise(dates)
        if consecutive_observed_sessions(date.fromisoformat(d), date.fromisoformat(e))
    }
    pairs = sample["decisions"]
    days = sorted(pairs.keys() & next_day.keys())
    orders, trades = differences(execution)
    stats = {
        "decisionDays": len(days),
        "excludedDays": len(pairs) - len(days),
        "unknownDays": 0,
        "checked": 0,
        "missing": 0,
        "hits": 0,
        "hitDays": 0,
        "targetDays": 0,
        "orderDays": len(orders),
        "fillDays": len(trades),
        "hitSameTargetDays": 0,
        "targetSameFillDays": 0,
        "examples": [],
    }
    for day in days:
        main, peer = pairs[day]
        changed = main != peer
        stats["targetDays"] += int(changed)
        filled = next_day[day] in trades
        stats["targetSameFillDays"] += int(changed and not filled)
        observed = checks.get(day) if checks is not None else None
        if observed is None:
            stats["unknownDays"] += 1
        values = observed or {}
        if values and "firstCheck" not in stats:
            stats["firstCheck"] = {"day": day, "code": next(iter(values))}
        hits = sorted(c for c, value in values.items() if value is True)
        stats["checked"] += sum(v is not None for v in values.values())
        stats["missing"] += sum(v is None for v in values.values())
        stats["hits"] += len(hits)
        stats["hitDays"] += int(bool(hits))
        stats["hitSameTargetDays"] += int(bool(hits) and not changed)
        if (hits or changed) and len(stats["examples"]) < 3:
            stats["examples"].append(
                {
                    "day": day,
                    "codes": hits[:3],
                    "targetChanged": changed,
                    "opening": next_day[day],
                    "fillChanged": filled,
                }
            )
    stats["reason"] = diagnosis(stats, missing)
    return stats


def report(request, study, checks=None):
    missing = unavailable(request["programs"][0]["code"], request)
    phases = {p: phase_report(study[p], study["dailyExecution"][p], checks, missing) for p in PHASES}
    return dict(
        comparator="PARENT" if request.get("revisionTrigger") else "INTERNAL", unavailableInputs=missing, **phases
    )


def path_for(root, job):
    return root / "strategy-trials" / f"effect-{int(job)}.json"


def digest(request, result):
    return sha256((request + "\n" + result).encode()).hexdigest()


def supplement(root, job, request, result):
    from .alpha_daily import get

    try:
        data = get(path_for(root, job))
        if data and data["job"] == job and data["digest"] == digest(request, result):
            report_data = data["report"]
            if (
                datetime.fromisoformat(report_data["created"]).tzinfo
                and report_data["comparator"] in ("PARENT", "INTERNAL")
                and isinstance(report_data["unavailableInputs"], list)
                and all(
                    isinstance(report_data[p]["reason"], str) and isinstance(report_data[p]["examples"], list)
                    for p in PHASES
                )
            ):
                return report_data
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return None


def history(db, root, cutoff, parent=None):
    """Only pass prior, dated development observations into a new research direction."""
    from .cross_research_feedback import previous_test

    rows = db.execute(
        """SELECT j.id,j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state='DONE' AND j.created<? AND json_extract(j.request,'$.researchDate')<?
          AND json_type(j.request,'$.dynamicParent.job')='integer'
          AND json_extract(j.request,'$.direction.pool')='MARKET_DAILY'
          AND json_extract(j.request,'$.portfolioAware')=1 AND json_type(j.request,'$.mechanismRevision') IS NULL
          AND json_type(j.request,'$.personalStudy') IS NULL
          AND (? IS NULL OR json_extract(j.request,'$.dynamicParent.job')=?)
        ORDER BY j.id DESC LIMIT 8""",
        (cutoff.isoformat(), str(cutoff.date()), parent, parent),
    )
    prior = []
    for job, raw_request, result in rows:
        request = json.loads(raw_request)
        if len(request.get("programs", [])) != 1:
            continue
        program = request["programs"][0]
        study = json.loads(result)["studies"].get(program["family"], {})
        effect = study.get("revisionEffect") or supplement(root, job, raw_request, result)
        if (
            not effect
            or effect.get("created", "9999") >= cutoff.isoformat()
            or study["development"]["end"] >= str(cutoff.date())
        ):
            continue
        prior.append(
            {
                "job": job,
                "parent": request["dynamicParent"]["job"],
                "name": program["name"],
                "through": study["development"]["end"],
                "comparator": effect["comparator"],
                "unavailableInputs": effect["unavailableInputs"],
                "development": effect["development"],
                **previous_test(study, cutoff),
            }
        )
    return prior
