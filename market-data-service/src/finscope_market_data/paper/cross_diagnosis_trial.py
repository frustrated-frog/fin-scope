"""Replay the sealed treatment and the original main strategy in two separate Docker guests."""

import json
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from ..snapshot_store import SnapshotStore
from . import cross_diagnosis_plan as plan
from . import (
    cross_effect,
    cross_enrollment,
    cross_flow_snapshot,
    cross_hypothesis,
    cross_job,
    cross_managed,
    cross_mechanism_study,
    cross_research_feedback,
    cross_revision,
)
from . import cross_experiment_archive as archive
from .cross_decay_recheck import ReviewTape
from .cross_execution import ArchivedTape
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_universe import DatedSelection
from .engine import SHANGHAI, money
from .python_runtime import PythonStrategy, image_id

PHASES = cross_revision.PHASES


class EmptyDates:
    """Supplement absent daily coverage only. Never overwrite terms or infer a distribution."""

    def __init__(self, lab, days):
        self.tape = ReviewTape(lab.path.parent, days, (days[0], days[-1]), lab.index_store, datetime.now(SHANGHAI))
        self.confirmed = {}
        self.unresolved = []

    def __call__(self, code, day):
        if code not in self.tape.rights:
            self.tape.rights[code] = self.tape.load(code)[1]
        try:
            events = self.tape.actions(code, day)
        except ValueError:
            events = None
        if events != []:
            self.unresolved.append(f"{day}/{code}")
            return None
        history = self.tape.full_history(code)
        self.confirmed[f"{day}/{code}"] = (history.evidence(day, day) if history else None) or {
            "source": "ARCHIVE"
        }
        return []


class FrozenList(DatedSelection):
    """Use the recorded ordered screen, never promote a newly ranked stock into the old universe."""

    def __init__(self, root, screen, previous):
        super().__init__(root, screen, "MARKET_DAILY")
        if screen.factors or screen.industryRelative or screen.model_dump(mode="json") != previous["rule"]:
            raise ValueError("初筛规则不一致或缺少原版复合评分")
        self.previous = previous["sessions"]
        self.reranked = []

    def shortlist(self, rows, day):
        saved = self.previous.get(day)
        if not saved or saved["universe"] != len(rows):
            raise ValueError(f"{day} 全市场截面覆盖与原研究不符")
        codes = saved["candidates"]
        if not codes or codes != saved["ready"] or len(codes) != len(set(codes)) or set(codes) - rows.keys():
            raise ValueError(f"{day} 原始候选名单或可用行情不完整")
        if codes != self.screen.select(rows):
            self.reranked.append(day)
        self.sessions[day] = {"universe": len(rows), "candidates": list(codes), "ready": []}
        return {code: rows[code] for code in codes}


class FailedComparison(ValueError):
    def __init__(self, phases, gaps, reranked):
        labels = {"development": "开发段", "holdout": "原留出段"}
        reason = "。".join(labels[k] + item["reason"] for k, item in phases.items() if item.get("reason"))
        self.gaps = gaps
        self.phases = phases
        self.reranked = reranked
        super().__init__(reason)


def verify_interval(parent, row, phase):
    key = "dailyExecution" if "dailyExecution" in parent else "execution"
    original, current = parent[key], row[key]
    old, new = original[phase], current[phase]
    if any(old[k] != new[k] for k in ("start", "end", "days", "capital", "benchmark")):
        raise ValueError("区间、本金或基准发生变化")
    first, last = old["start"], old["end"]
    before, after = (
        {d: s for d, s in item["selection"]["sessions"].items() if first <= d <= last} for item in (parent, row)
    )
    if not before:
        raise ValueError("缺少原始初筛名单")
    cross_mechanism_study.verify_inputs(before, after)
    for day, saved in before.items():
        if saved.get("weights") != after[day].get("control"):
            raise ValueError(f"{day} 原版目标未复现")
    if original["method"] != current["method"]:
        raise ValueError("撮合方式不一致")
    if key == "dailyExecution":
        if any(first <= d <= last for tape in (original, current) for d in tape.get("unavailableDates", {})):
            raise ValueError("日线开盘资料存在缺口")
        if original["participation"] != current["participation"]:
            raise ValueError("日线撮合条款不一致")
    else:
        gaps = cross_revision.tape_gaps(row)
        if phase in gaps:
            raise cross_revision.IncompleteRevision({phase: gaps[phase]})
        cross_flow_snapshot.check_review(old["tradeReview"], new["controlReview"], legacy=False)
    cross_revision.verify_parent_ledger(old, new, phase)
    if not all(cross_research_feedback.complete(sample) for sample in (old, new)):
        pending = sorted({s for s in row.get("actionReview", {}).get("unresolved", []) if first <= s[:10] <= last})
        if pending:
            raise ValueError(f"权益待核 {len(pending)} 个证券日，最早 {pending[0]}")
        raise ValueError("估值、行情或权益资料不完整")


def validate(parent, row):
    for phase in PHASES:
        verify_interval(parent, row, phase)


def comparison(sample, stats, outcome):
    def leg(side):
        summary = sample[side]
        return {
            "net": money(sample["capital"] * summary["net"]),
            "fees": summary["fees"],
            "fills": summary["fills"],
            "drawdown": summary["maximumDrawdown"],
        }

    return {
        "start": sample["start"],
        "end": sample["end"],
        "benchmark": sample["benchmark"],
        "strategy": leg("strategy"),
        "control": leg("control"),
        "hits": stats["hits"],
        "hitDays": stats["hitDays"],
        "missing": stats["missing"],
        "checked": stats["checked"],
        "targetDays": stats["targetDays"],
        "fillDays": stats["fillDays"],
        "test": outcome,
    }


def checked_intervals(parent, row, frozen, checks):
    """A data gap in one account window does not invalidate a separately funded window."""
    execution = row.get("dailyExecution") or row["execution"]
    phases, gaps = {}, {}
    for phase in PHASES:
        try:
            verify_interval(parent, row, phase)
        except ValueError as error:
            phases[phase] = {"reason": str(error)}
            gaps.update(getattr(error, "gaps", {}))
            continue
        sample = execution[phase]
        stats = cross_effect.phase_report(row[phase], sample, checks, [])
        outcome = cross_hypothesis.evaluate(sample, frozen["plan"]["metric"], frozen["capital"], stats)
        phases[phase] = comparison(sample, stats, outcome)
    if any("reason" in item for item in phases.values()):
        raise FailedComparison(phases, gaps, len(row.get("frozenScreen", {}).get("reranked", [])))
    return phases


def assess(row, frozen, checks):
    execution = row.get("dailyExecution") or row["execution"]
    if all(execution[p].get("matchesOriginalControl") for p in PHASES):
        row["replicatesControl"] = True
    row["revisionEffect"] = {
        "comparator": "PARENT",
        "unavailableInputs": [],
        **{p: cross_effect.phase_report(row[p], execution[p], checks, []) for p in PHASES},
    }
    cross_hypothesis.attach({"revisionPlan": frozen["plan"], "capital": frozen["capital"]}, row)
    tier, reasons = cross_enrollment.assess(row)
    for phase in PHASES:
        reason = row["revisionTest"][phase].get("reason")
        if reason:
            tier = None
            reasons.append(("开发段" if phase == "development" else "原留出段") + reason)
    row["paperTier"] = cross_enrollment.PaperTier.EXPLORATORY if tier else None
    row["tierReasons"] = ["历史日期已使用，仅探索模拟", *reasons]
    row["review"] = "历史复验，两组分别执行子版和原主策略。原留出段已用于历史研究，不能作为新样本。"


def replay(lab, prior, sealed):
    identity, request, parent = prior
    frozen = sealed["result"]
    if image_id() != identity["image"]:
        raise ValueError("执行镜像与原研究不一致")
    root = lab.path.parent
    program = DynamicProgram.model_validate(frozen["candidate"])
    original = request["programs"][0]
    end, capital = frozen["through"], frozen["capital"]
    panel = CrossPanel(root, lab.index_store, str(program.start), end)
    cross_mechanism_study.verify_dates(panel, program, end)
    selection = (
        FrozenList(root, program.screen, parent["selection"])
        if identity["source"] == "daily"
        else DatedSelection(root, program.screen, "MARKET_DAILY")
    )
    row = {k: v for k, v in frozen["candidate"].items() if k != "code"}
    row.update(
        portfolioAware=True,
        source=parent.get("source"),
        funding=parent["funding"],
        versions=[],
        revisionOf={"job": identity["parent"], "through": end, "comparison": program.controlDescription},
    )
    with (
        PythonStrategy(program.code, identity["image"]) as runtime,
        PythonStrategy(original["code"], identity["image"]) as baseline,
    ):
        if identity["source"] == "daily":
            review = EmptyDates(lab, panel.days)
            dev, hold, execution = cross_managed.evaluate(
                panel,
                program,
                runtime,
                capital,
                selection,
                baseline=baseline,
                local_only=True,
                action_review=review,
            )
            row["dailyExecution"] = execution
            row["frozenScreen"] = {"reranked": selection.reranked}
            row["actionReview"] = {"confirmed": review.confirmed, "unresolved": sorted(set(review.unresolved))}
        else:
            dev, hold, execution, validation = cross_mechanism_study.evaluate(
                panel,
                program,
                runtime,
                capital,
                selection,
                request["researchSource"]["id"],
                end,
                False,
                baseline=baseline,
                parent=parent,
                local_only=True,
            )
            row.update(execution=execution, validation=validation)
    if set(selection.sessions) != set(panel.days):
        raise ValueError("缺少可核对的收盘决策")
    row.update(
        development=dev, holdout=hold, selection=cross_job.selection_record(panel, program, selection, dev, hold)
    )
    # Compare the same JSON representation as the original stored result (including lists and tuples).
    row = json.loads(cross_job.encoded(row))
    row["trialComparison"] = checked_intervals(parent, row, frozen, runtime.revision_checks)
    assess(row, frozen, runtime.revision_checks)
    return row


def run(lab, job):
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        prior = plan.parent(db, job)
    sealed = plan.seal(lab, prior, datetime.now(SHANGHAI))
    target = plan.folder(lab.path.parent, job)
    identity = {"plan": sealed["digest"]}
    result = archive.read(target / "history.json", identity)
    if not result:
        try:
            row = replay(lab, prior, sealed)
        except ValueError as error:
            failure = {"reason": str(error), "gaps": getattr(error, "gaps", {})}
            if isinstance(error, FailedComparison):
                failure.update(phases=error.phases, reranked=error.reranked)
            path = target / ("blocked-" + archive.digest(failure) + ".json")
            archive.publish(path, identity, datetime.now(SHANGHAI), failure)
            raise
        result = archive.publish(target / "history.json", identity, datetime.now(SHANGHAI), row)
    validate(prior[2], result["result"])
    return sealed, result


def candidates(lab):
    with ArchivedTape.read(lab.path) as db:
        jobs = db.execute(
            "SELECT id FROM paper_job WHERE state='DONE' AND auto_key GLOB 'daily-candidate:*' ORDER BY id"
        )
        return [row[0] for row in jobs]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("jobs", type=int, nargs="*")
    parser.add_argument("--all", action="store_true", help="逐一筛选注册的全市场候选原版")
    parser.add_argument("--observe", action="store_true", help="仅为通过两段核验的方案开设全新配对模拟账户")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    if bool(args.jobs) == args.all:
        parser.error("请指定原研究编号或使用 --all")
    lab = SimpleNamespace(
        path=args.data_dir / "paper-trading.db",
        index_store=SnapshotStore(args.data_dir / "market-data-snapshots.db", read_only=True),
    )
    for job in candidates(lab) if args.all else args.jobs:
        print(f"#{job} 核验原版与预设假设", flush=True)
        try:
            _, saved = run(lab, job)
        except ValueError as error:
            print(f"#{job} 未评价 {error}", flush=True)
            continue
        row = saved["result"]
        print(job, row["paperTier"], *(row["revisionTest"][phase] for phase in PHASES), flush=True)
        if args.observe and row["paperTier"]:
            from . import cross_diagnosis_books
            from .lab import PaperLab

            paper = PaperLab(lab.path, None, index_store=lab.index_store)
            print("独立配对模拟研究", cross_diagnosis_books.register(paper, job), flush=True)


if __name__ == "__main__":
    main()
