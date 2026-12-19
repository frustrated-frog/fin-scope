"""Compare a single preselected objective on each independent execution book."""
from datetime import datetime
from enum import StrEnum

from . import cross_effect
from .cross_enrollment import finite
from .cross_research_feedback import SIDES, complete
from .engine import SHANGHAI, money

AUTHOR = """
只从 parent.observations 选择一条研究依据，evidenceNumber 是从 1 开始的序号。引用真实记录，严禁捏造。
adaptation 写明如何用决策时可见的输入改动一条规则。counterexample 写一个即使条件触发也可能适得其反的市场情形。
如选择含 diagnosis 的线索，针对该阶段提出可证伪的改动，保留其他规则。核对父版已有限制，不能宣称能避开信号当晚的跳空。
预先指定一个 primaryMetric，NET 比较扣费净额是否增加，FEES 比较税费是否减少，DRAWDOWN 比较最大回撤幅度是否缩小。
两段分开核对。降费或降低回撤可能牺牲净额，不能直接推断整体改善。运行时禁止读取研究依据。
"""
REVIEW = """
revisionTest 是回测前选定的主指标及分段核对结果。gap 是主策略减对照，NET、FEES 单位元，DRAWDOWN 单位百分点。
先判断能否评价，再解释主指标与扣费净额是否同向。成交相同、资料不足、未触发都不能算有效改善。
不得改换主指标，不把重复使用的日期当新样本。INTERNAL 比较内部对照，不能声称战胜原主策略。
"""


class Metric(StrEnum):
    NET = "NET"
    FEES = "FEES"
    DRAWDOWN = "DRAWDOWN"


def plan(request, candidate, observations):
    return {
        "parent": request["dynamicParent"]["job"],
        "comparator": "PARENT" if request.get("revisionTrigger") else "INTERNAL",
        "basis": observations[candidate.evidenceNumber - 1],
        "metric": candidate.primaryMetric,
        "change": candidate.adaptation,
        "counterexample": candidate.counterexample,
    }


def differences(sample, metric):
    main, peer = (sample[side] for side in SIDES)
    net = money(money(main["net"] * sample["capital"]) - money(peer["net"] * sample["capital"]))
    if metric == Metric.FEES:
        gap = money(main["fees"] - peer["fees"])
    elif metric == Metric.DRAWDOWN:
        if not all(finite(leg.get("maximumDrawdown")) and 0 <= leg["maximumDrawdown"] <= 1 for leg in (main, peer)):
            return {"reason": "缺少可核对的最大回撤"}
        gap = round(100 * (main["maximumDrawdown"] - peer["maximumDrawdown"]), 6)
    else:
        gap = net
    return {"gap": gap, "netGap": net, "met": gap > 0 if metric == Metric.NET else gap < 0}


def evaluate(sample, metric, capital, checks):
    if not complete(sample) or sample.get("capital") != capital:
        return {"reason": "本金、估值、行情或权益资料不完整"}
    for side, key in zip(SIDES, ("orders", "controlOrders"), strict=True):
        orders = sample.get(key)
        if not isinstance(orders, list):
            return {"reason": "缺少委托明细"}
        fills = [o for o in orders if o["action"] == "成交"]
        if len(fills) != sample[side]["fills"] or money(sum(o["fee"] for o in fills)) != money(sample[side]["fees"]):
            return {"reason": "成交笔数或费用与明细不符"}
    _, trades = cross_effect.differences(sample)
    if not trades:
        return {"reason": "两组实际成交相同", "fillDays": 0}
    if checks is not None:
        if checks.get("unknownDays") or not checks.get("checked"):
            return {"reason": "新增条件缺少可核验的判断记录", "fillDays": len(trades)}
        if not checks.get("hits"):
            return {"reason": "新增条件未触发，不能归因于本次改动", "fillDays": len(trades)}
    return {"fillDays": len(trades), **differences(sample, metric)}


def attach(request, row):
    frozen = request.get("revisionPlan")
    if not frozen:
        return
    execution = row.get("dailyExecution") or row["execution"]
    metric = Metric(frozen["metric"])
    outcome = {**frozen, "assessedAt": datetime.now(SHANGHAI).isoformat()}
    for phase in cross_effect.PHASES:
        sample = execution[phase]
        checks = None if request.get("mechanismRevision") else row.get("revisionEffect", {}).get(phase, {})
        if any(sample["start"] <= d <= sample["end"] for d in execution.get("unavailableDates", {})):
            outcome[phase] = {"reason": "日线开盘行情存在缺口"}
        else:
            outcome[phase] = evaluate(sample, metric, request["capital"], checks)
    row["revisionTest"] = outcome
