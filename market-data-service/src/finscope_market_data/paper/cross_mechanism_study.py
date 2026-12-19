"""Frozen daily signals with raw five-minute execution and consecutive validation blocks."""
import asyncio
from datetime import date, datetime

from ..forecast.trading_calendar import consecutive_observed_sessions
from . import cross_contracts, cross_flow_snapshot, cross_flows, cross_managed, cross_migration
from .alpha_daily import save
from .cross_trial_tape import TrialDailyTape, VerifiedOpeningTape
from .engine import SHANGHAI

METHOD = "RAW_FIRST_5M_TARGET_V1"


def validation_blocks(sample, size=10):
    """Attribute continuous P&L to non-overlapping blocks. No resets, fitting or selection."""
    curve = sample["curve"]
    levels = sample["indexCurve"]
    blocks = []
    previous = [1., 1., 1.]
    for i in range(0, len(curve), size):
        block = curve[i:i + size]
        last, strategy, control = block[-1]
        values = [strategy, control, levels[last]]
        changes = [v / p - 1 for v, p in zip(values, previous)]
        blocks.append(dict(start=block[0][0], end=last, days=len(block), net=changes[0],
                           control=changes[1], benchmark=changes[2]))
        previous = values
    return blocks


def verify_dates(panel, program, end):
    days = list(map(date.fromisoformat, panel.days))
    if (not days or days[0] != program.start or str(days[-1]) != end
            or len(days) < program.holdoutDays + 12 or any(not panel.members.get(d) for d in panel.days)
            or not all(consecutive_observed_sessions(a, b) for a, b in zip(days, days[1:]))):
        raise ValueError("研究区间缺少连续指数、当日证券名单或足够的开发样本")


def run_phase(panel, program, runtime, selection, days, frames, capital, fill, *, baseline=None, frozen=None,
              captured=None, local_only=False):
    first = {}
    for day in days:
        for code in frames[day]:
            first.setdefault(code, day)
    required = {c: [d for d in days if d >= start] for c, start in first.items()}
    daily = TrialDailyTape(selection.root, days, required, panel.days[0], panel.days[-1], fill, local_only=local_only)
    if daily.errors:
        raise ValueError("缺少未复权收盘包 " + ",".join(sorted(daily.errors)))
    tape = VerifiedOpeningTape(daily, days, fill=fill)
    tape.frozen_openings = frozen or {}
    projected, executed = cross_managed.run_phase(panel, days, program, runtime, capital, selection, tape, frames,
                                                 daily=True, fill=fill, five_minute=True, baseline=baseline)
    if fill and tape.gaps:
        tape.prepare(tape.gaps, True)
        tape.gaps.clear()
        projected, executed = cross_managed.run_phase(panel, days, program, runtime, capital, selection, tape, frames,
                                                     daily=True, fill=fill, five_minute=True, baseline=baseline)
    executed["openingGaps"] = {code: sorted(gaps) for code, gaps in tape.gaps.items()}
    executed["actionErrors"] = daily.action_errors
    if daily.empty_evidence:
        executed["emptyActionEvidence"] = daily.empty_evidence
    executed["suspensions"] = tape.suspensions
    if captured is not None:
        captured.update(tape.captured_openings)
    return projected, executed


def attach_flows(panel, selection, frames, key, end, fill, prior, *, recorded_before=None):
    if fill and not prior:
        asyncio.run(cross_flows.backfill(selection.root, selection.sessions, end))
    length = 6 if key == "migration" else 3
    coverage = cross_flows.attach_prior(selection.root, frames, sorted(panel.index), end, length=length,
                                        recorded_before=recorded_before)
    for day, data in coverage.items():
        if not cross_flows.usable(data):
            raise ValueError(f"{day} 缺少足够的历史资金流")
        selection.sessions[day]["flowCoverage"] = data
        if key == "migration":
            frozen = prior[day]["migration"] if prior else None
            sector = cross_migration.attach(frames[day], frozen=frozen)
            if not sector or (prior and sector != frozen):
                raise ValueError(f"{day} 缺少可复现的行业资金证据")
            selection.sessions[day]["migration"] = sector
    return coverage


def verify_inputs(before, after):
    """Compare the ordered daily shortlist and each dated evidence field independently."""
    if before.keys() != after.keys():
        day = min(before.keys() ^ after.keys())
        raise ValueError(f"{day} 五分钟复验日期与原研究不一致")
    for day, saved in before.items():
        current = after[day]
        fields = (saved.keys() | current.keys()) - {"allocations", "weights", "control"}
        for field in sorted(fields):
            if field not in saved or field not in current or saved[field] != current[field]:
                label = "初筛名单或顺序" if field in ("universe", "candidates", "ready") else "时点证据"
                raise ValueError(f"{day} {label}未复现（{field}），停止比较")


def evaluate(panel, program, runtime, capital, selection, key, end, fill, *, baseline=None, frozen_contracts=None,
             parent=None, freeze_inputs=False, local_only=False):
    diagnostics = dict(mechanism=key)
    snapshot = parent and parent["validation"].get("flowSnapshot")
    prior = parent["selection"]["sessions"] if parent else None
    frozen, captured = {}, {}
    if snapshot:
        frames, frozen = cross_flow_snapshot.restore(selection, key, panel.days, parent, panel)
        diagnostics["flowSnapshot"] = snapshot
    elif key == "contracts":
        if prior:
            frozen_contracts = {d: session["contracts"] for d, session in prior.items()}
        frames = cross_contracts.schedule(panel, selection, frozen=frozen_contracts)
        events = [e for s in selection.sessions.values() for e in s["contracts"]["events"]]
        diagnostics.update(events=len(events), eligible=sum(not e["reason"] for e in events),
                           eventDays=sum(bool(s["contracts"]["events"]) for s in selection.sessions.values()))
    else:
        frames = cross_managed.schedule(panel, panel.days, selection, program.cadence)
        if set(frames) != set(panel.days) or not all(frames.values()):
            raise ValueError("缺少当日可用初筛截面")
    if key in ("inflow", "migration"):
        if snapshot:
            coverage = {d: item["flowCoverage"] for d, item in selection.sessions.items()}
        else:
            cutoff = datetime.fromisoformat(parent["_recordedAt"]) if prior else None
            coverage = attach_flows(panel, selection, frames, key, end, fill, prior, recorded_before=cutoff)
            if prior:
                diagnostics["flowArchiveThrough"] = cutoff.isoformat()
            if prior and key == "migration":
                diagnostics["legacyMigration"] = True
                frozen = cross_flow_snapshot.legacy_openings(selection.root, panel.days, parent["_recordedAt"])
        diagnostics.update(complete=sum(c["complete"] for c in coverage.values()),
                           screened=sum(c["screened"] for c in coverage.values()))
    if parent:
        verify_inputs(prior, selection.sessions)
    execution = dict(method=METHOD)
    split = len(panel.days) - program.holdoutDays
    samples = {}
    for phase, days in (("development", panel.days[:split]), ("holdout", panel.days[split:])):
        samples[phase], execution[phase] = run_phase(
            panel, program, runtime, selection, days, frames, capital, fill, baseline=baseline,
            frozen=frozen, captured=captured, local_only=local_only)
    if freeze_inputs and key in ("inflow", "migration"):
        diagnostics["flowSnapshot"] = cross_flow_snapshot.freeze(
            selection, key, frames, openings=captured, panel=panel)
    diagnostics["blocks"] = validation_blocks(execution["holdout"])
    return samples["development"], samples["holdout"], execution, diagnostics


def archive(root, request, result):
    folder = root / "strategy-trials" / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(SHANGHAI).isoformat()
    source = request["researchSource"]["id"]
    path = folder / f"candidate-{source}-{stamp.replace(':', '')}.json"
    save(path, dict(created=stamp, request=request, result=result))
    return path
