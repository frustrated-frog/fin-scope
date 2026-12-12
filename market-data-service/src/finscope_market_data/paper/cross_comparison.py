"""Replay archived Astra jobs without changing their program, result or paper accounts."""
import asyncio
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
from pathlib import Path

from ..research_panel import stock_key
from ..snapshot_store import SnapshotStore
from . import cross_daily_execution, cross_execution, cross_flows, cross_live, cross_variants
from .alpha_daily import get, save
from .cross_cycle import CycleProgram, persistence, record_exposure
from .cross_focus import concentration, valuations
from .cross_opportunity import entry_metrics, quality_inputs
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_timing import TimingProgram, environment, execution_outcomes
from .cross_universe import DatedSelection
from .cross_variants import DESCRIPTION, Rule, Variant
from .engine import SHANGHAI
from .python_runtime import PythonStrategy

PHASES = ("development", "holdout")


def fingerprint(program):
    return hashlib.sha256(json.dumps(program, sort_keys=True).encode()).hexdigest()


def path_for(root, job):
    return root / "strategy-trials" / f"daily-{int(job)}.json"


def latest_job(root):
    """Keep the latest comparison reachable after its parent leaves the rolling job list."""
    ids = (item.stem.removeprefix("daily-") for item in (root / "strategy-trials").glob("daily-*.json"))
    return max((int(key) for key in ids if key.isascii() and key.isdecimal() and len(key) < 19), default=None)


def summary(root, job, request):
    programs = request.get("programs", [])
    if len(programs) != 1:
        return None
    try:
        data = get(path_for(root, job))
        if (data and data["job"] == job and data["asOf"] == request["researchDate"]
                and data["fingerprint"] == fingerprint(programs[0]) and data["capital"] == request["capital"]
                and all("candidates" in data["phases"][p]["flow"] for p in PHASES)):
            return {k: data[k] for k in ("asOf", "capital", "phases", "created")}
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return None


def _focus_summary(dev, trial):
    """Describe feasibility in the development sample without giving Astra the order tape."""
    samples = dev.get("positions", {}).get(trial["rule"], {})
    valid = [s for s in samples.values() if s is not None]
    result = {}
    if valid:
        result.update(valuedDays=len(valid), meanStocks=sum(s["count"] for s in valid) / len(valid),
                      peakStockWeight=max(s["largest"] for s in valid))
    events = [event for signals in trial.get("signals", {}).values() for event in signals]
    if trial["rule"] == Rule.WINNER.name:
        waits = Counter(e["reason"] for e in events if e["kind"] == "WINNER_WAIT")
        result.update(skippedTopUps=dict(waits), proposedTopUps=sum(e["kind"] == "WINNER" for e in events),
                      filledTopUps=sum(e["kind"] == "WINNER" and e.get("shares", 0) > 0 for e in events))
    if trial["rule"] in (Rule.REGIME_NEW.name, Rule.BUFFER.name, Rule.RECOVERY.name):
        result["reducedBudgetDays"] = sum(e["kind"] == "BUDGET" and e["base"] > e["target"] for e in events)
    return result


def development_reference(root, parent, axis, cutoff):
    request = dict(programs=[parent["program"]], capital=parent["capital"], researchDate=parent["through"])
    study = summary(root, parent["job"], request)
    if not study or study["created"] >= cutoff.isoformat():
        return None
    rules = {"ENTRY": (*cross_variants.ENTRY, Rule.MARKET, Rule.REBOUND),
             "EXIT": (*cross_variants.EXIT, Rule.CONFIRM, Rule.DELAY, Rule.VOL_TRAIL, Rule.STAGED, Rule.NO_REFILL),
             "CASH_QUALITY": (Rule.GROWTH, Rule.QUALITY),
             "PEER_TREND": (Rule.INDUSTRY,),
             "DURATION": cross_variants.HOLDING,
             "DURABLE": (Rule.DURABLE,),
             "REENTRY": (Rule.REENTRY,),
             "BUDGET": (Rule.REGIME, Rule.REGIME_NEW),
             "FAIR_GROWTH": (Rule.DURABLE, Rule.PEER_VALUE, Rule.FAIR_GROWTH),
             "MARGINAL": (Rule.REGIME_NEW, Rule.BUFFER, Rule.RECOVERY),
             "CONCENTRATION": (Rule.TWO, Rule.FOUR, Rule.WINNER),
             "SELECTION": (Rule.QUALITY, Rule.ROTATE, Rule.PERSIST, Rule.DECAY_ROTATE, Rule.TILT, Rule.QUALIFIED)}
    relevant = {rule.name for rule in (Rule.ORIGINAL, *rules[axis])}
    dev = study["phases"]["development"]
    rows = []
    for trial in dev["rows"]:
        if trial["rule"] not in relevant:
            continue
        row = {k: v for k, v in trial.items() if k not in ("series", "signals")}
        if axis in ("FAIR_GROWTH", "MARGINAL", "CONCENTRATION"):
            row.update(_focus_summary(dev, trial))
        rows.append(row)
    return dict(start=dev["start"], end=dev["end"], rows=rows)


def inputs(panel, selection, days, flows, sessions, *, quality=None, prices=None):
    frames, scores, required, market, opportunities = {}, {}, {}, {}, {}
    for day in days:
        rows = panel.rows(day)
        if not rows:
            if day in sessions:
                raise ValueError("缺少原始截面 " + day)
            continue
        frame = selection.shortlist(rows, day)
        if day not in sessions or list(frame) != sessions[day]["ready"]:
            raise ValueError("初筛名单与归档不一致 " + day)
        market[day] = environment(panel, day, rows)
        if prices is not None:
            prices[day] = valuations(rows, frame)
        frames[day] = frame
        for code in frame:
            required.setdefault(code, day)
        snapshot = quality_inputs(panel, day, rows, frame)
        if quality is not None:
            quality[day] = snapshot
        opportunities[day] = entry_metrics(panel, day, frame, flows, snapshot)
        strength = cross_variants.industry_strength(rows)
        scores[day] = cross_variants.quality_scores(panel, day, frame, strength, flows)
    if not frames:
        raise ValueError("研究区间无可用截面")
    needs = {c: [d for d in days if d >= first] for c, first in required.items()}
    coverage = dict(reported=sum(map(len, scores.values())), candidates=sum(map(len, frames.values())),
                    candidateDays=sum(bool(frame) for frame in frames.values()))
    return frames, scores, needs, coverage, market, opportunities


def paired_replay(panel, days, capital, tape, frames, pair, positions):
    sample = dict(curve=[[day] for day in days], decisions={})
    decisions = {}
    previous = dict(zip(days[1:], days))

    def decide(day, end, books):
        for book, variant in zip(books, pair):
            if variant.rule.name in positions:
                positions[variant.rule.name][day] = concentration(panel, day, book)
            if isinstance(variant.parent, CycleProgram):
                variant.parent.settle(day, book["positions"])
            if variant.repeat:
                variant.repeat.settle(day, book["positions"], panel.features.dates)
            if variant.rule in (*cross_variants.BUDGET, *cross_variants.MARGINAL):
                record_exposure(book, variant.signals.get(previous.get(day), []), day)
            if variant.profit:
                variant.profit.record_close(book, variant.signals.get(previous.get(day), []), day)
        if day not in frames:
            for book, variant in zip(books, pair):
                if variant.rule == Rule.DELAY:
                    variant.delay.settle(book["positions"], panel.features.dates[day])
            return None
        rows = frames[day]
        raw = tape.closes(day, rows.keys())
        targets = []
        for book, variant in zip(books, pair):
            weights, policy = cross_live.decide_portfolio(book, rows, day, variant, capital, end, False, raw, panel)
            weights, policy = variant.manage(day, weights, policy, book, rows, raw)
            cross_live.activate_allocation(book, rows, weights, policy)
            targets.append(weights)
        # Record quantity constraints at decision time, before the matcher consumes them.
        decisions[day] = []
        for book, target in zip(books, targets):
            limits = (book.get("crossAllocation") or {}).get("profitReductions", {})
            decisions[day].append((target, {c: n for c, n in limits.items() if target and c in target}))
        return targets

    replay = cross_execution.replay(panel, sample, tape, capital, on_close=decide,
                                    target_match=cross_daily_execution.match_targets)
    return replay, decisions


def compare_phase(panel, runtime, days, capital, selection, flows, sessions, *, timing=False, daily_quality=False,
                  daily_cycle=None):
    quality = {} if daily_quality else None
    prices = {}
    frames, scores, required, coverage, market, opportunities = inputs(
        panel, selection, days, flows, sessions, quality=quality, prices=prices
    )
    histories = persistence(panel, frames)
    if timing:
        runtime = TimingProgram(runtime, panel, market, quality=quality)

    def variant_for(rule):
        runner = runtime
        if daily_cycle:
            runner = CycleProgram(runtime, panel, daily_cycle, histories, prices=prices)
        return Variant(runner, rule, panel, scores, market, opportunities, histories, prices)

    tape = cross_daily_execution.DailyTape(selection.root, days, required)
    if tape.errors:
        raise ValueError("缺少原始日线包 " + ",".join(sorted(tape.errors)))
    results, codes = [], set()
    baseline = None
    rules = list(Rule)
    positions = {r.name: {} for r in rules if r in cross_variants.FOCUS_RULES or r in (
        Rule.ORIGINAL, Rule.DURABLE, Rule.REGIME_NEW)}
    for offset in range(0, len(rules), 2):
        pair = [variant_for(rule) for rule in rules[offset:offset+2]]
        if len(pair) == 1:
            pair.append(variant_for(Rule.ORIGINAL))
        replay, decisions = paired_replay(panel, days, capital, tape, frames, pair, positions)
        for i, variant in enumerate(pair[:len(rules) - offset]):
            key, order_key = ("strategy", "orders") if i == 0 else ("control", "controlOrders")
            targets = [decisions.get(d, (None, None))[i] for d in days[:-1]]
            if baseline is None:
                baseline = targets
            changes = sum(x != y for x, y in zip(targets, baseline))
            leg = replay[key]
            orders = replay[order_key]
            codes.update(event["code"] for event in orders if event["action"] == "成交")
            execution_outcomes(days, variant.signals, orders)
            for day, events in variant.signals.items():
                for event in events:
                    if event["kind"] == "BUDGET":
                        continue
                    members = panel.members.get(day, {})
                    event["name"] = members.get(stock_key(event["code"]), {}).get("name")
                    if "donor" in event:
                        event["donorName"] = members.get(stock_key(event["donor"]), {}).get("name")
                    if "candidate" in event:
                        event["candidateName"] = members.get(stock_key(event["candidate"]), {}).get("name")
            series = [point[i + 1] - 1 for point in replay["curve"]] if leg["net"] is not None else []
            metadata = {"followUp": True} if variant.rule in cross_variants.FOLLOW_UP else {}
            if variant.rule in cross_variants.EARNINGS:
                metadata["covered"] = sum(map(len, histories.values()))
            if variant.rule in cross_variants.PRICED:
                metadata["covered"] = sum(len(values) if variant.rule == Rule.PEER_VALUE else
                                          len(values.keys() & histories[day].keys()) for day, values in prices.items())
            if variant.rule in (*cross_variants.SELECTION, Rule.OPPORTUNITY):
                factor = "BLEND" if variant.rule == Rule.OPPORTUNITY else variant.rule.name
                metadata["covered"] = sum(len(s[factor]) for s, _ in opportunities.values())
            results.append(dict(rule=variant.rule.name, label=variant.rule.value, description=DESCRIPTION[variant.rule],
                                **metadata,
                                series=series, signals={d: v for d, v in variant.signals.items() if v},
                                changedDays=changes, **{k: leg[k] for k in (
                                    "net", "maximumDrawdown", "meanExposure", "fees", "fills",
                                    "staleMarks", "unresolvedActionDays", "requested"
                                )}))
    return dict(start=days[0], end=days[-1], days=len(days), benchmark=replay["benchmark"], positions=positions,
                benchmarkSeries=[replay["indexCurve"][d] - 1 for d in days],
                market=[asdict(market[d]) if d in market else dict(day=d) for d in days],
                flow=coverage, rows=results), codes


def run(root, job, *, fill_flows=False):
    with cross_execution.ArchivedTape.read(root / "paper-trading.db") as db:
        record = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
                            WHERE j.state='DONE' AND j.id=?""", (job,)).fetchone()
    if not record:
        raise ValueError("研究尚未完成或不存在")
    request, result = map(json.loads, record)
    if (not request.get("portfolioAware") or request["direction"]["pool"] != "MARKET_DAILY"
            or len(request["programs"]) != 1):
        raise ValueError("需要一套沪深日频持仓策略")
    raw = request["programs"][0]
    program = DynamicProgram.model_validate(raw)
    if program.cadence != "DAILY":
        raise ValueError("逐日进出比较只适用于日频决策")
    study = result["studies"][program.family]
    store = SnapshotStore(root / "market-data-snapshots.db")
    first, last = request["researchStart"], request["researchDate"]
    panel = CrossPanel(root, store, first, last)
    sessions = study["selection"]["sessions"]
    if fill_flows:
        asyncio.run(cross_flows.backfill(root, sessions, last))
    flows = cross_flows.lagged(root, sessions, last, sorted(panel.index))
    selection = DatedSelection(root, program.screen, "MARKET_DAILY")
    phases, traded = {}, set()
    with PythonStrategy(program.code, result["image"]) as runtime:
        for phase in PHASES:
            archived = study["dailyExecution"][phase]
            days = [point[0] for point in archived["curve"]]
            if not days or not set(days) <= set(panel.days) or archived["capital"] != request["capital"]:
                raise ValueError("缺少归档日期或本金不一致")
            row, codes = compare_phase(panel, runtime, days, archived["capital"], selection, flows,
                                       sessions, timing=request.get("dailyTiming", False),
                                       daily_quality=request.get("dailyQuality", False),
                                       daily_cycle=request.get("dailyCycle"))
            phases[phase] = row
            traded.update(codes)
    data = dict(job=job, asOf=last, created=datetime.now(SHANGHAI).isoformat(), capital=request["capital"],
                fingerprint=fingerprint(raw), phases=phases, traded=sorted(traded))
    path = path_for(root, job)
    path.parent.mkdir(exist_ok=True)
    save(path, data)
    return data


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser(description="同池、同本金、同撮合，比较日频策略入场、退出和选股方式")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--job", type=int, required=True)
    parser.add_argument("--fill-flows", action="store_true", help="补取历史日资金流，仅供事后研究")
    args = parser.parse_args()
    report = run(args.data_dir, args.job, fill_flows=args.fill_flows)
    for name, phase in report["phases"].items():
        print(name, phase["start"], phase["end"], phase["flow"])
        for row in phase["rows"]:
            print(row["label"], row["net"], row["maximumDrawdown"], row["fills"], row["unresolvedActionDays"])
