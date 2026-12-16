"""Replay the same frozen strategy on two books with independent opening rules."""
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path

from ..snapshot_store import SnapshotStore
from . import (
    cross_candidate_study,
    cross_job,
    cross_lot_retention,
    cross_mechanism_study,
    cross_revision,
)
from .cross_allocation import RankedTargets
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_universe import DatedSelection
from .engine import SHANGHAI, money
from .lab import PaperLab
from .python_runtime import PythonStrategy, image_id


class PreserveLots:
    """Only opt the experimental book in. Both sandboxes run the parent's unchanged source."""

    def __init__(self, runtime):
        self.runtime = runtime

    def decide_cross_section(self, *args, **kwargs):
        plan = self.runtime.decide_cross_section(*args, **kwargs)
        if not isinstance(plan, RankedTargets):
            return plan
        if plan.openingPolicy is not None:
            raise ValueError("原版已启用开盘执行规则，不能作为默认整手对照")
        return plan.model_copy(update={"openingPolicy": cross_lot_retention.RULE})


def turnover(orders):
    return money(sum(money(e["price"] * e["quantity"]) for e in orders if e["action"] == "成交"))


def effects(sample, capital):
    main, base = sample["strategy"], sample["control"]
    attribution = sample["contributions"]
    if (attribution.get("reason") or any(row["net"] is None or row["meanExposure"] is None for row in (main, base))
            or any(sample[key].get("reason") for key in ("tradeReview", "controlReview"))):
        raise ValueError("缺少完整净值、收盘仓位或逐笔交易归因")
    net = money(capital * (main["net"] - base["net"]))
    saved = money(base["fees"] - main["fees"])
    if net != attribution["net"] or saved != attribution["feeEffect"] or attribution["residual"] != 0:
        raise ValueError("费用或期末权益未与逐日归因核平")
    decisions = sample.get("lotDecisions", [[], []])[0]
    turnover_delta = money(turnover(sample["orders"]) - turnover(sample["controlOrders"]))
    return {
        "retained": sum(d["retained"] for d in decisions), "reviewed": len(decisions),
        "fills": main["fills"] - base["fills"], "turnover": turnover_delta,
        "exposure": main["meanExposure"] - base["meanExposure"],
        "drawdown": main["maximumDrawdown"] - base["maximumDrawdown"],
        "net": net, "saved": saved, "other": money(net - saved),
    }


def evaluate(lab, parent, *, fill=False):
    with lab.db() as db:
        record = cross_revision.parent_record(db, parent)
    if not record:
        raise ValueError("需要已完成的原始五分钟日频候选研究")
    original, study, lock = record
    if original["capital"] != cross_candidate_study.CAPITAL or lock["image"] != image_id():
        raise ValueError("原研究本金或执行环境与本次复验不一致")
    program = DynamicProgram.model_validate(original["programs"][0])
    root, end = lab.path.parent, original["researchDate"]
    panel = CrossPanel(root, lab.index_store, original["researchStart"], end)
    cross_mechanism_study.verify_dates(panel, program, end)
    selection = DatedSelection(root, program.screen, "MARKET_DAILY")
    with PythonStrategy(program.code, lock["image"]) as runtime, PythonStrategy(program.code, lock["image"]) as baseline:
        development, holdout, execution, diagnostics = cross_mechanism_study.evaluate(
            panel, program, PreserveLots(runtime), original["capital"], selection, lock["mechanism"], end, fill,
            baseline=baseline, parent=study)
    sessions = cross_job.selection_record(panel, program, selection, development, holdout)
    cross_revision.verify_comparison(study, {"execution": execution, "selection": sessions, "validation": diagnostics})
    comparison = {phase: effects(execution[phase], original["capital"]) for phase in cross_revision.PHASES}
    diagnostics["openingStudy"] = {"job": parent, "rule": cross_lot_retention.RULE, "comparison": comparison}
    experiment = program.model_copy(update={
        "name": "开盘保留整手 · " + program.name,
        "hypothesis": "收盘目标与实持相同时，保留因开盘换算将被小额卖出的股数，能提高扣费后权益。",
        "falsifier": "若留出段扣费后权益未超过原主策略，或最大回撤扩大，则不支持替换原执行规则。",
        "adaptation": "只保留低于最低佣金门槛的部分减仓。按开盘价校验单股、总仓位及买单资金，保留清仓与主动减仓。",
        "controlDescription": f"原主策略 #{parent} 以开盘价重新分配整手，两组使用相同源码和独立账户。",
    })
    request, result = cross_candidate_study.assemble(
        lab, lock["mechanism"], parent, end, experiment, lock["image"], development, holdout, execution,
        sessions, diagnostics)
    request.update(researchOnly=True, origin="开盘整手执行对照", openingStudy={
        "job": parent, "rule": cross_lot_retention.RULE, "digest": lock["digest"]})
    row = result["studies"][program.family]
    row["tierReasons"] = ["仅作历史执行对照，不开模拟账户"]
    hold = comparison["holdout"]
    if not any(info["retained"] for info in comparison.values()):
        verdict = "两段均未触发保留，无法评估增益。"
    elif hold["net"] <= 0 or hold["drawdown"] > 0:
        verdict = "留出段未同时满足收益提高和回撤不扩大。"
    else:
        verdict = "留出段满足比较条件，待新样本验证。"
    row["review"] = (f"留出段税费节省 {hold['saved']:+.2f} 元，扣费后权益差 {hold['net']:+.2f} 元。{verdict}"
                     "复用原研究区间，两组成交后的持仓和后续目标可以不同。")
    return request, result


def register(lab, request, result):
    """Register a history-only record atomically, outside candidate and automatic revision queues."""
    spec = request["openingStudy"]
    key = f"opening-study:{spec['job']}:{spec['rule']}:{spec['digest']}"
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        parent = cross_revision.parent_record(db, spec["job"])
        if not parent or parent[2]["digest"] != spec["digest"]:
            raise ValueError("原研究在复验中发生变化，取消登记")
        study = result["studies"][parent[0]["programs"][0]["family"]]
        if (not request.get("researchOnly") or spec["rule"] != cross_lot_retention.RULE or study["versions"]
                or request["programs"][0]["code"] != parent[0]["programs"][0]["code"]
                or request["capital"] != parent[0]["capital"] or result["image"] != parent[2]["image"]):
            raise ValueError("开盘复验仅允许保留冻结源码、环境与本金的历史对照")
        cross_revision.verify_comparison(parent[1], study)
        existing = db.execute("SELECT id FROM paper_job WHERE auto_key=?", (key,)).fetchone()
        if existing:
            return existing[0]
        job = db.execute("INSERT INTO paper_job(state,request,created,auto_key,log) VALUES('DONE',?,?,?,?)",
                         (cross_job.encoded(request), datetime.now(SHANGHAI).isoformat(), key,
                          cross_job.encoded(["开盘执行对照 · 仅历史复验"]))).lastrowid
        cross_job.save(db, job, result)
        return job


def main():
    parser = ArgumentParser(description="以原研究主策略核对开盘整手保留效果")
    parser.add_argument("--parent", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--fill", action="store_true", help="补取缺少的历史行情、权益和资金流")
    parser.add_argument("--register", action="store_true", help="仅将已核对的历史结果登记到日频研究")
    args = parser.parse_args()
    lab = PaperLab(args.data_dir / "paper-trading.db", None,
                   index_store=SnapshotStore(args.data_dir / "market-data-snapshots.db", read_only=True))
    request, result = evaluate(lab, args.parent, fill=args.fill)
    print(cross_mechanism_study.archive(args.data_dir, request, result))
    study = next(iter(result["studies"].values()))
    print(cross_job.encoded(study["validation"]["openingStudy"]))
    if args.register:
        print("研究编号", register(lab, request, result))


if __name__ == "__main__":
    main()
