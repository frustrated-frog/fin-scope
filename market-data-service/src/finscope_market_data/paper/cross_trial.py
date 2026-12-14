"""Read-only paired strategy experiments, independent of running jobs and paper accounts."""
from argparse import ArgumentParser
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path

from ..snapshot_store import SnapshotStore
from . import cross_contributions, cross_daily_execution, cross_execution, cross_live
from .alpha_daily import save
from .cross_comparison import PHASES, fingerprint
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_timing import environment
from .cross_trial_rules import DESCRIPTIONS, PULLBACK, QUALITY, Intervention, Trial
from .cross_trial_tape import OpeningTape, TrialDailyTape
from .cross_universe import DatedSelection
from .engine import SHANGHAI
from .python_runtime import PythonStrategy


def load(root, job):
    with cross_execution.ArchivedTape.read(root / "paper-trading.db") as db:
        row = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
                         WHERE j.id=? AND j.state='DONE'""", (job,)).fetchone()
    if not row:
        raise ValueError("研究不存在或尚未完成")
    request, result = map(json.loads, row)
    if (not request.get("portfolioAware") or request["direction"]["pool"] != "MARKET_DAILY"
            or len(request["programs"]) != 1 or request.get("dailyTiming") or request.get("dailyCycle")):
        raise ValueError("需要单一、标准日频持仓策略")
    program = DynamicProgram.model_validate(request["programs"][0])
    study = result["studies"][program.family]
    if program.cadence != "DAILY" or study["dailyExecution"]["method"] != "TDX_DAILY_OPEN_TARGET_V2":
        raise ValueError("需要日频决策和整手目标回测")
    return request, result["image"], program, study


def prepare(panel, selection, days, sessions, fill):
    frames, market, first_seen = {}, {}, {}
    for day in days:
        rows = panel.rows(day)
        if not rows:
            if day in sessions:
                raise ValueError("缺少归档截面 " + day)
            continue
        frame = selection.shortlist(rows, day)
        if day not in sessions or list(frame) != sessions[day]["ready"]:
            raise ValueError("候选名单与归档不一致 " + day)
        frames[day] = frame
        market[day] = environment(panel, day, rows)
        for code in frame:
            first_seen.setdefault(code, day)
    required = {c: [d for d in days if d >= first] for c, first in first_seen.items()}
    tape = TrialDailyTape(selection.root, days, required, min(sessions), max(sessions), fill)
    if tape.errors:
        raise ValueError("缺少日线包 " + ",".join(sorted(tape.errors)))
    return frames, market, tape


def replay(panel, days, capital, frames, tape, pair):
    recorder = cross_contributions.Recorder()
    sample = dict(curve=[[day] for day in days], decisions={})
    minute = isinstance(tape, OpeningTape)
    books_seen = []

    def on_close(day, end, books):
        if not books_seen:
            books_seen.extend(books)
        for variant, book in zip(pair, books):
            variant.settle(book)
        if day not in frames:
            return None
        rows = frames[day]
        raw = tape.closes(day, rows.keys())
        targets = []
        for variant, book in zip(pair, books):
            weights, policy = cross_live.decide_portfolio(book, rows, day, variant, capital, end, False, raw,
                                                         panel, market_close=variant.market[day])
            weights = variant.finish(day, weights, book, rows)
            cross_live.activate_allocation(book, rows, weights, policy)
            targets.append(weights)
        return targets

    result = cross_execution.replay(panel, sample, tape, capital, attribution=recorder, on_close=on_close,
                                    target_match=tape.match if minute else cross_daily_execution.match_targets)
    records = []
    for i, variant in enumerate(pair):
        arm = result["strategy" if i == 0 else "control"]
        orders = result["orders" if i == 0 else "controlOrders"]
        missing = sorted(tape.by_book[id(books_seen[i])]) if minute else []
        skipped = {d: c for d, (c, _) in variant.skipped.items()}
        review = cross_contributions.trade_review(recorder.points[i], capital, panel=panel, detail=True, skipped=skipped)
        previous = dict(zip(days[1:], days))
        for switch in review.get("switches", []):
            candidate = variant.skipped.get(previous.get(switch["day"]))
            switch["source"] = candidate[1] if candidate else None
        reason = review.get("reason")
        if missing:
            reason = f"缺少 {len(missing)} 个股票交易日的开盘五分钟行情"
        elif arm["net"] is None or arm["staleMarks"] or arm["unresolvedActionDays"]:
            reason = reason or "撮合、收盘或权益数据不足"
        unresolved = sorted({key for p in recorder.points[i] for key in p.get("unresolvedActions", [])})
        records.append(dict(unresolved=unresolved, rule=variant.rule.name, label=variant.rule.value, description=DESCRIPTIONS[variant.rule],
                            reason=reason, gaps=missing, metrics=arm, orders=orders, review=review,
                            signals=variant.signals, series=[p[i + 1] for p in result["curve"]]))
    return records


def verify(row, archive):
    # Later verification can resolve unknown no-action dates without altering a cent of the account.
    prior = archive["strategy"]
    metrics = dict(row["metrics"])
    if metrics["unresolvedActionDays"] <= prior["unresolvedActionDays"]:
        metrics["unresolvedActionDays"] = prior["unresolvedActionDays"]
    if (row["series"] != [p[1] for p in archive["curve"]] or row["orders"] != archive["orders"]
            or metrics != prior):
        raise ValueError("原策略逐日权益、成交或统计与归档不一致，未发布实验")


def requests_for(records, days):
    required = defaultdict(set)
    for row in records:
        for order in row["orders"]:
            required[order["code"]].add(order["at"][:10])
        for trade in row["review"].get("trades", []):
            required[trade["code"]].update(d for d in days if trade["start"] <= d <= trade.get("end", days[-1]))
    return required


def run_phase(panel, runtime, selection, study, phase, rules, capital, fill):
    archive = study["dailyExecution"][phase]
    days = [p[0] for p in archive["curve"]]
    if not days or not set(days) <= set(panel.days) or archive["capital"] != capital:
        raise ValueError("归档日期或本金不一致")
    frames, market, daily = prepare(panel, selection, days, study["selection"]["sessions"], fill)
    minute = OpeningTape(daily, days, fill=fill)

    def simulate(tape):
        records = []
        for offset in range(0, len(rules), 2):
            group = rules[offset:offset + 2]
            pair = [Intervention(r, runtime, panel, market) for r in group]
            if len(pair) == 1:
                pair.append(Intervention(Trial.BASE, runtime, panel, market))
            if tape is minute:
                minute.by_book.clear()
            rows = replay(panel, days, capital, frames, tape, pair)
            if not records and tape is daily:
                verify(rows[0], archive)
            records.extend(rows[:len(group)])
        return records

    approximate = simulate(daily)
    minute.prepare(requests_for(approximate, days), fill)
    actual = simulate(minute)
    if fill and minute.gaps:
        # Execution differences can require a name that was never traded on the daily tape.
        minute.prepare(minute.gaps, True)
        minute.gaps.clear()
        actual = simulate(minute)
    return dict(days=days, benchmark=[archive["indexCurve"][day] for day in days],
                daily=approximate, minute=actual, errors=minute.minutes.errors,
                actionErrors=daily.action_errors, originalUnresolved=archive["strategy"]["unresolvedActionDays"])


def run(root, job, *, fill=False):
    request, image, program, study = load(root, job)
    rules = PULLBACK if request.get("researchSource", {}).get("id") == "recovery" else QUALITY
    first, last, capital = request["researchStart"], request["researchDate"], request["capital"]
    panel = CrossPanel(root, SnapshotStore(root / "market-data-snapshots.db", read_only=True), first, last)
    selection = DatedSelection(root, program.screen, "MARKET_DAILY")
    phases = {}
    with PythonStrategy(program.code, image) as runtime:
        for phase in PHASES:
            phases[phase] = run_phase(panel, runtime, selection, study, phase, rules, capital, fill)
    data = dict(job=job, asOf=last, capital=capital, created=datetime.now(SHANGHAI).isoformat(),
                fingerprint=fingerprint(request["programs"][0]), phases=phases)
    directory = root / "strategy-trials"
    directory.mkdir(exist_ok=True)
    archive = directory / "runs"
    archive.mkdir(exist_ok=True)
    save(archive / f"trial-{job}-{data['created'].replace(':', '')}.json", data)
    save(directory / f"trial-{job}.json", data)
    return data


if __name__ == "__main__":
    parser = ArgumentParser(description="日频策略单项干预与开盘五分钟执行复核")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--job", required=True, type=int)
    parser.add_argument("--fill", action="store_true", help="用已有行情适配器补取所需未复权五分钟线")
    args = parser.parse_args()
    report = run(args.data_dir, args.job, fill=args.fill)
    for name, phase in report["phases"].items():
        for daily, minute in zip(phase["daily"], phase["minute"]):
            print(name, daily["label"], daily["reason"] or daily["metrics"]["net"],
                  minute["reason"] or minute["metrics"]["net"])
