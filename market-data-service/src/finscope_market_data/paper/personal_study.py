"""Personal-only research. Shared observations, isolated selection, cash and frozen evidence."""
import ast
from collections import Counter
from contextlib import ExitStack
from inspect import getsource

from . import (
    cross_enrollment,
    cross_job,
    cross_mechanism_study,
    cross_protocol,
    cross_revision,
    personal_cost_study,
)
from .cross_execution import ArchivedTape
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_universe import DatedSelection, UniverseScreen
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE
from .personal_micro import CostRuntime
from .personal_profile import PersonalRuntime, Profile
from .python_runtime import PythonStrategy


def _defensive(ctx):
    positions = ctx["positionDetails"]
    choices = []
    for code, row in ctx["rows"].items():
        risk = row["volatility_20"]
        trend = row["relative_momentum_20"]
        week = row["momentum_5"]
        if risk and trend is not None and week is not None and trend > 0 and week >= 0:
            choices.append((risk, code))
    ranked = [code for _, code in sorted(choices)]
    keep = []
    for code, pos in sorted(positions.items()):
        if pos["stale"]:
            keep.append(code)
        elif pos["price"] > .93 * pos["averageCost"] and pos["holdingCalendarDays"] < 21:
            if not ctx["control"] and pos["holdingCalendarDays"] < 10:
                keep.append(code)
        else:
            ranked = [c for c in ranked if c != code]
    return dict(ranked=keep + [c for c in ranked if c not in keep], slots=3, exposure=.90,
                maxWeight=.30, rebalanceBand=.05)


def independent(start, holdout):
    return DynamicProgram(
        name="低波趋势 · 延长持有", family="LOW_RISK", cadence="DAILY", start=start, holdoutDays=holdout,
        hypothesis="对仍未触发退出条件的持仓延长持有，能否减少小额换手并提高扣费收益？",
        originalMethod="取二十日平均成交额居前的股票，近二十日上涨且五日未跌，优先低波动。",
        adaptation="持有前十个自然日优先保留。触及成本的 93% 或满 21 个自然日退出。最多三席，单股不超过 30%。",
        controlDescription="同一可交易范围及风险退出，每日重新排名，不优先保留前十日持仓。",
        falsifier="留出段若未减少成交税费，或扣费后收益未领先对照，则不支持延长持有。",
        code=getsource(_defensive).replace("def _defensive(", "def decide(", 1),
        screen=UniverseScreen(filters=[], rankBy="avg_amount_20", descending=True, count=120))


def _budget(ctx):
    held = ctx["positionDetails"]
    keep = []
    for code, pos in sorted(held.items()):
        if pos["stale"] or (pos["price"] > .93 * pos["averageCost"] and pos["holdingCalendarDays"] < 10):
            keep.append(code)
    choices = []
    for code, row in ctx["rows"].items():
        if code in held:
            continue
        risk, trend, week = row["volatility_20"], row["relative_momentum_20"], row["momentum_5"]
        if not risk or trend is None or week is None or trend <= 0 or week < 0:
            continue
        if not ctx["control"]:
            price = ctx["rawCloses"].get(code)
            if not price:
                continue
            gross = price * (200 if code.startswith(("688", "689")) else 100) * 1.0005
            if gross + max(5., gross * .0003) > .15 * ctx["equity"]:
                continue
        choices.append((risk, code))
    return dict(ranked=keep + [code for _, code in sorted(choices)], slots=6, exposure=.9,
                maxWeight=.30, rebalanceBand=.05)


def lot_study(start, holdout):
    return DynamicProgram(
        name="六席低波 · 整手预算顺延", family="LOW_RISK", cadence="DAILY", start=start, holdoutDays=holdout,
        hypothesis="按六席均分的预算预筛新仓，能否降低整手造成的目标偏离并改善扣费后收益？",
        originalMethod="日均成交额前 120 名中，近二十日上涨且近五日未跌的候选按低波动优先。",
        adaptation="预留一成现金，新仓一手含费超过权益的 15% 时顺延。持有满十个自然日或跌至成本的 93% 时退出。",
        controlDescription="相同筛选、六席、总仓位和退出规则，仅取消新仓的一手 15% 预算预筛。两组均受画像上限约束。",
        falsifier="留出段若平均目标偏离未下降，或扣费后收益未领先对照，则不支持整手预算顺延。",
        code=getsource(_budget).replace("def _budget(", "def decide(", 1),
        screen=UniverseScreen(filters=[], rankBy="avg_amount_20", descending=True, count=120))


def same_rule(program, previous):
    if program.screen.model_dump(mode="json") != previous["screen"] or program.cadence != previous["cadence"]:
        return False
    try:
        return ast.dump(ast.parse(program.code)) == ast.dump(ast.parse(previous["code"]))
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("个人研究源码语法无效") from exc


def author(invoke, request):
    profile = Profile.model_validate(request["profile"])
    source = {"kind": "个人专项", "profile": profile.model_dump(exclude={"automatic"}),
              "fees": {"commissionRate": COMMISSION_RATE, "minimum": MIN_COMMISSION,
                       "sellTax": SELL_TAX, "slippage": SLIPPAGE},
              "priorDevelopment": request["priorDevelopment"], "forward": request.get("feedback")}
    direction = {"pool": "MARKET_DAILY", "idea": (
        "独立提出适合该虚拟账户的新假设与可证伪对照。固定 DAILY，最多初筛 300 只。"
        "全市场初筛后，仅提供主板和画像开启的板块，gem 为创业板，star 为科创板。"
        "不含基金和北交所。考虑单股上限、现金、整手、最低佣金、风险退出与实际持仓。"
        "开盘首根五分钟撮合。不得以日期或证券代码特判。不读取历史留出结果。"
        "优先验证 forward.idea。一次只改变一个机制，对照移除该机制。forward.samples 仅是模拟账户汇总，"
        "job 为空的是统一组合，禁止与独立账户相加。turnover 为双边成交额除期初权益，switchDays 为同日买卖天数，"
        "missed 为开盘目标未持有次数，zeroLots 为有报价但整手分配为零的次数，空值代表未记录。"
        "trades 的 ENTRY、ADD、TRIM、EXIT 为建仓、加仓、部分减仓、清仓笔数，micro 为佣金占比至少 0.5% 的加减仓笔数。"
        "premium 为最低佣金相对按比例计费多付的金额，不能视为可节省金额。peakWeight 是最大收盘单股权重。"
        "不要把首次建仓和清仓当作可以省略的微调。短期反馈只能提出问题，不能据此调参或宣称策略有效。历史样本属于复验。")}
    context = {"capital": profile.capital, "direction": direction, "researchSource": source, "portfolioAware": True}
    program = cross_protocol.author_dynamic(invoke, context, request["researchStart"], request["holdoutDays"])
    if program.cadence != "DAILY" or program.screen.count > 300:
        raise ValueError("专项研究需要日频决策且初筛不超过 300 只")
    return program


def original(path, parent):
    if not path.is_file():
        raise ValueError("全市场研究档案尚未建立")
    with ArchivedTape.read(path) as db:
        record = cross_revision.parent_record(db, parent)
    if not record:
        raise ValueError("请选择已完成的全市场日频五分钟原版研究")
    return record


def reference(study, selection, execution, profile):
    before, after = (study["selection"]["sessions"], selection["sessions"])
    omit = {"weights", "control", "allocations"}
    if before.keys() != after.keys():
        raise ValueError("原版与适配版观察日不同")
    for day in before:
        if any(before[day].get(key) != after[day].get(key) for key in (before[day].keys() | after[day].keys()) - omit):
            raise ValueError(f"{day} 原版时点输入已变，停止登记")
    summary = {}
    for phase in cross_revision.PHASES:
        sample = study["execution"][phase]
        if sample["indexCurve"] != execution[phase]["indexCurve"] or cross_enrollment.incomplete_tape(sample):
            raise ValueError("原版基准或行情档案不可比")
        buys = [e for e in sample["orders"] if e["side"] == "BUY" and e["action"] == "成交"]
        blocked = Counter(e["code"] for e in buys if not profile.permits(e["code"]))
        summary[phase] = {"capital": sample["capital"], "net": sample["strategy"]["net"],
                          "buys": len(buys), "blocked": sum(blocked.values()), "excluded": dict(blocked)}
    return summary


def evaluate(lab, request):
    profile = Profile.model_validate(request["profile"])
    program = DynamicProgram.model_validate(request["programs"][0])
    root, end = lab.path.parent, request["researchDate"]
    panel = CrossPanel(root, lab.index_store, request["researchStart"], end)
    cross_mechanism_study.verify_dates(panel, program, end)
    selection = DatedSelection(root, program.screen, "MARKET_DAILY")
    contracts = None
    if request["personalStudy"] == "COST" and request["mechanism"] == "contracts":
        contracts = personal_cost_study.contracts(lab, request)
    with ExitStack() as stack:
        sandbox = stack.enter_context(PythonStrategy(program.code, request["image"]))
        baseline = None
        if request["personalStudy"] == "COST":
            runner = CostRuntime(sandbox, profile)
            original = stack.enter_context(PythonStrategy(program.code, request["image"]))
            baseline = PersonalRuntime(original, profile)
        else:
            runner = PersonalRuntime(sandbox, profile)
        dev, hold, execution, validation = cross_mechanism_study.evaluate(
            panel, program, runner, profile.capital, selection, request["mechanism"], end, True,
            baseline=baseline, frozen_contracts=contracts)
    sessions = cross_job.selection_record(panel, program, selection, dev, hold)
    for phase in cross_revision.PHASES:
        sample = execution[phase]
        if cross_enrollment.incomplete_tape(sample):
            raise ValueError(f"{phase} 开盘行情、收盘估值或权益核验不完整，补齐后可重试")
        for arm in ("orders", "controlOrders"):
            profile.check({e["code"] for e in sample[arm]})
        if sample["tradeReview"].get("reason") or sample["controlReview"].get("reason"):
            raise ValueError("逐笔归因未完成，停止登记")
    row = program.model_dump(mode="json", exclude={"code"})
    row.update(portfolioAware=True, selection=sessions, development=dev, holdout=hold, execution=execution,
               versions=[], validation=validation, personalProfile=request["profile"], personalAudit=runner.audit,
               funding={"amount": profile.capital, "reason": "按冻结个人画像独立核算"})
    if request.get("parent"):
        source, previous, lock = original(lab.source_path, request["parent"])
        if (request["lock"] != lock or request["image"] != lock["image"]
                or source["programs"] != request["programs"]):
            raise ValueError("原版源码、研究档案或运行镜像发生变化")
        validation["reference"] = reference(previous, sessions, execution, profile)
    tier, reasons = cross_enrollment.assess(row)
    row.update(paperTier=tier, tierReasons=reasons)
    return {"asOf": end, "image": request["image"], "studies": {program.family: row}}
