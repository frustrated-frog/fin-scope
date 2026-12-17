"""Inspect one archived daily branch inside the original guest. Never replace the study or its books."""

import ast
import json
from argparse import ArgumentParser
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from ..snapshot_store import SnapshotStore
from . import cross_effect, cross_managed
from .alpha_daily import save
from .cross_execution import ArchivedTape
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_universe import DatedSelection
from .engine import SHANGHAI
from .python_runtime import PythonStrategy


def instrument(source, line):
    tree = ast.parse(source)
    targets = [n for n in ast.walk(tree) if isinstance(n, ast.If) and n.lineno == line]
    if len(targets) != 1 or "revision_check" in source:
        raise ValueError("须选择旧版策略中一处未记录过的个股 if 条件")
    branch = targets[0]
    branch.test = ast.Call(
        func=ast.Name(id="revision_check", ctx=ast.Load()),
        args=[ast.Name(id="code", ctx=ast.Load()), branch.test],
        keywords=[],
    )
    return ast.unparse(tree)


def verify(study, selection, replay):
    sessions = study["selection"]["sessions"]
    # Terminal closes cannot produce orders in this phase. Still verify their NAV and opening fills.
    excluded, rights = [], []
    dev, holdout, execution = replay
    for phase, sample in zip(cross_effect.PHASES, (dev, holdout)):
        archived = study["dailyExecution"][phase]
        if any(
            execution[phase][k] != archived[k]
            for k in ("capital", "curve", "orders", "controlOrders", "indexCurve")
        ):
            raise ValueError(f"{phase} 委托或净值没有复现")
        for side in ("strategy", "control"):
            before, after = dict(archived[side]), dict(execution[phase][side])
            old_count, new_count = (
                before.pop("unresolvedActionDays", None),
                after.pop("unresolvedActionDays", None),
            )
            if before != after:
                raise ValueError(f"{phase} {side} 账户指标没有复现")
            if old_count != new_count:
                rights.append({"phase": phase, "side": side, "archived": old_count, "replay": new_count})
        for day, *_ in archived["curve"]:
            old, new = sessions.get(day, {}), selection.sessions.get(day, {})
            if any(old.get(k) != new.get(k) for k in ("ready", "candidates")) or study[phase]["decisions"].get(
                day
            ) != sample["decisions"].get(day):
                if day != archived["curve"][-1][0]:
                    raise ValueError(f"{day} 初筛、候选顺序或目标没有复现")
                excluded.append(day)
    return {"terminalChanges": excluded, "rightsChanges": rights}


def run(root, job, line):
    with ArchivedTape.read(root / "paper-trading.db") as db:
        record = db.execute(
            """SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.state='DONE' AND j.id=?""",
            (job,),
        ).fetchone()
    if not record:
        raise ValueError("研究不存在或未完成")
    request, result = map(json.loads, record)
    if not cross_effect.supported(request) or len(request["programs"]) != 1:
        raise ValueError("仅支持全市场日线开盘持仓迭代")
    program = DynamicProgram.model_validate(request["programs"][0])
    study = result["studies"][program.family]
    source = instrument(program.code, line)
    store = SnapshotStore(root / "market-data-snapshots.db", read_only=True)
    panel = CrossPanel(root, store, request["researchStart"], request["researchDate"])
    selection = DatedSelection(root, program.screen, "MARKET_DAILY")
    baseline = (
        PythonStrategy(request["dynamicParent"]["program"]["code"], result["image"])
        if request.get("revisionTrigger")
        else nullcontext()
    )
    with PythonStrategy(source, result["image"]) as runtime, baseline as control:
        replay = cross_managed.evaluate(
            panel,
            program,
            runtime,
            request["capital"],
            selection,
            baseline=control,
            timing=request.get("dailyTiming"),
            daily_quality=request.get("dailyQuality"),
            daily_cycle=request.get("dailyCycle"),
        )
    audit = verify(study, selection, replay)
    report = cross_effect.report(request, study, runtime.revision_checks)
    report.update(probeLine=line, **audit, created=datetime.now(SHANGHAI).isoformat())
    path = cross_effect.path_for(root, job)
    path.parent.mkdir(exist_ok=True)
    save(path, {"job": job, "digest": cross_effect.digest(*record), "report": report})
    return report


if __name__ == "__main__":
    parser = ArgumentParser(description="只读核对已归档日频迭代的个股条件，生成独立触发报告")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--job", type=int, required=True)
    parser.add_argument("--line", type=int, required=True, help="冻结源码中以 code 为证券代码的 if 所在行")
    args = parser.parse_args()
    print(json.dumps(run(args.data_dir, args.job, args.line), ensure_ascii=False))
