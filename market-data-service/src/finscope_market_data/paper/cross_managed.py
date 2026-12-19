"""Run the dynamic strategy on the book settled by the actual research matcher."""
from types import SimpleNamespace

from . import cross_contributions, cross_daily_execution, cross_execution, cross_live, cross_pnl, cross_screen
from .cross_cycle import CycleProgram, persistence
from .cross_focus import valuations
from .cross_opportunity import quality_inputs
from .cross_panel import period
from .cross_position_ledger import snapshot as position_snapshot
from .cross_timing import TimingProgram, environment
from .personal_costs import concentration
from .personal_profile import PersonalRuntime


def schedule(panel, days, selection, cadence, *, fill=False, market=None, quality=None, prices=None):
    frames = {}
    prior = None
    for day in days:
        rows = panel.rows(day)
        if not rows:
            continue
        if market is not None:
            market[day] = environment(panel, day, rows)
        frames[day] = selection.shortlist(rows, day)
        if prices is not None:
            prices[day] = valuations(rows, frames[day])
        if quality is not None:
            quality[day] = quality_inputs(panel, day, rows, frames[day])
    selection.complete(frames, fill=fill)
    scheduled = {}
    for day, selected in frames.items():
        key = period(day, cadence)
        if key == prior or (not selected and selection.sessions[day]["candidates"]):
            continue
        prior = key
        scheduled[day] = selected
    return scheduled


def run_phase(panel, days, program, runtime, capital, selection, tape, frames, *, daily, fill, baseline=None,
              daily_cycle=None, prices=None, five_minute=False):
    sample = dict(curve=[[d] for d in days], decisions={})
    warmed = set()
    same_as_control = baseline is not None
    runners = [runtime, baseline if baseline is not None else runtime]
    if daily_cycle:
        histories = persistence(panel, frames) if daily_cycle in ("DURABLE", "FAIR_GROWTH") else None
        # A frozen parent must receive its original contract, even on the child's book.
        for i in range(1 if baseline is not None else 2):
            runners[i] = CycleProgram(runtime, panel, daily_cycle, histories, prices=prices)

    def on_close(day, end, books):
        nonlocal same_as_control
        for runner, book in zip(runners, books):
            if isinstance(runner, CycleProgram):
                runner.settle(day, book["positions"])
        if day not in frames:
            return None
        rows = frames[day]
        prices_tape = tape.daily if five_minute else tape
        raw = prices_tape.closes(day, rows.keys()) if daily else {}
        pair, policies = [], []
        for i, book in enumerate(books):
            runner = runners[i]
            weights, policy = cross_live.decide_portfolio(
                book, rows, day, runner, capital, end, bool(i) and baseline is None, raw, panel
            )
            if not i and same_as_control:
                # Ask the old control on the very same book until it makes a different decision.
                # No third set of orders or cash flows enters either of the measured accounts.
                old_weights, old_policy = cross_live.decide_portfolio(
                    book, rows, day, baseline, capital, end, True, raw, panel
                )
                same_as_control = (weights == old_weights and
                                   (policy or {}).get("maxWeight") == (old_policy or {}).get("maxWeight"))
            cross_live.activate_allocation(book, rows, weights, policy)
            pair.append(weights)
            policies.append(policy)
        if any(policies):
            selection.sessions[day]["allocations"] = policies
        if not daily:
            # Fetch execution quotes only after deciding. Never revise earlier fills on a later retry.
            new = {code for weights in pair for code in weights or {}} - warmed
            remaining = [d for d in days if d > day]
            if new and remaining:
                tape.warm(dict.fromkeys(new, remaining), fill)
                warmed.update(new)
        return pair

    matcher = cross_daily_execution.match_targets if daily else cross_live.match_targets
    if five_minute:
        matcher = tape.match
    attribution = cross_contributions.Recorder()
    executed = cross_execution.replay(panel, sample, tape, capital, target_match=matcher, on_close=on_close,
                                     attribution=attribution)
    executed["contributions"] = cross_contributions.compare(attribution.points, capital, executed["indexCurve"])
    if daily:
        if not isinstance(runtime, PersonalRuntime):
            executed["positionLedger"] = position_snapshot(attribution.points[0])
        executed["tradeReview"] = cross_contributions.trade_review(
            attribution.points[0], capital, panel=panel, detail=True)
        executed["controlReview"] = cross_contributions.trade_review(
            attribution.points[1], capital, panel=panel, detail=True)
        if not five_minute:
            executed["pnlAttribution"] = cross_pnl.historical(executed)
            executed.pop("controlReview")
            executed["tradeReview"].pop("trades", None)
            executed["tradeReview"].pop("switches", None)
    if five_minute:
        executed["unresolved"] = sorted({claim for arm in attribution.points for p in arm
                                          for claim in p.get("unresolvedActions", [])})
    if five_minute and isinstance(runtime, PersonalRuntime):
        executed["concentration"] = {
            arm: concentration([p for p in points if p["at"][11:16] == "15:00"])
            for arm, points in zip(("strategy", "control"), attribution.points)
        }
    if baseline is not None:
        executed["matchesOriginalControl"] = same_as_control
    # The fractional chart is a projection of frozen decisions. It never drives the next signal.
    projected = cross_screen.sample(panel, days, program, runtime, capital, aligned=True,
                                    selection=selection, frozen=sample["decisions"])
    return projected, executed


def evaluate(panel, program, runtime, capital, selection, *, fill=False, baseline=None, timing=False,
             daily_quality=False, daily_cycle=None, local_only=False, action_review=None):
    days = [d for d in panel.days if d >= str(program.start)]
    split = len(days) - program.holdoutDays
    if split < 12:
        raise ValueError("档案日频样本无法覆盖所选开发段与留出段")
    phases = {"development": days[:split], "holdout": days[split:]}
    daily = selection.mode == "MARKET_DAILY"
    samples, execution = {}, {}
    errors = {}
    for phase, dates in phases.items():
        market = {} if timing else None
        quality = {} if daily_quality else None
        prices = {} if daily_cycle == "FAIR_GROWTH" else None
        frames = schedule(panel, dates, selection, program.cadence, fill=fill, market=market, quality=quality,
                          prices=prices)
        runner = TimingProgram(runtime, panel, market, quality=quality) if timing else runtime
        if daily:
            first_seen = {}
            for day, rows in frames.items():
                for code in rows:
                    first_seen.setdefault(code, day)
            required = {c: [d for d in dates if d >= start] for c, start in first_seen.items()}
            tape = cross_daily_execution.DailyTape(
                selection.root, dates, required, local_only=local_only, action_review=action_review
            )
        else:
            tape = cross_execution.ArchivedTape(selection.root, dates[0], dates[-1])
        samples[phase], execution[phase] = run_phase(panel, dates, program, runner, capital, selection,
                                                     tape, frames, daily=daily, fill=fill, baseline=baseline,
                                                     daily_cycle=daily_cycle, prices=prices)
        errors.update(tape.errors)
    if daily:
        execution.update(method="TDX_DAILY_OPEN_TARGET_V2", participation=cross_daily_execution.PARTICIPATION,
                         unavailableDates=errors)
    else:
        execution.update(dataErrors=errors)
    return samples["development"], samples["holdout"], execution


def replay_frozen(study, phase, tape, recorder):
    """Reprice the archived targets with the allocation constraints actually used at each close."""
    archived = study["dailyExecution"][phase]
    sample = study[phase]
    panel = SimpleNamespace(index=archived["indexCurve"])

    def restore(day, end, books):
        pair = sample["decisions"].get(day)
        if pair:
            session = study["selection"]["sessions"][day]
            ready = dict.fromkeys(session["ready"])
            for book, weights, policy in zip(books, pair, session.get("allocations", [None, None]), strict=True):
                cross_live.activate_allocation(book, ready, weights, policy)
        return pair

    return cross_execution.replay(panel, {**sample, "decisions": dict(sample["decisions"])}, tape,
                                  archived["capital"], attribution=recorder, on_close=restore,
                                  target_match=cross_daily_execution.match_targets)


def supplement(root, study):
    """Replay frozen targets without regenerating signals or replacing any archived measurements."""
    if not study.get("portfolioAware") or study.get("dailyExecution", {}).get("method") != "TDX_DAILY_OPEN_TARGET_V2":
        raise ValueError("仅支持已归档的整手日线持仓研究")
    additions = {}
    for phase in ("development", "holdout"):
        archived = study["dailyExecution"][phase]
        sample = study[phase]
        dates = [row[0] for row in sample["curve"]]
        tape = cross_daily_execution.DailyTape(root, dates, cross_execution.needs(sample))
        recorder = cross_contributions.Recorder()
        result = replay_frozen(study, phase, tape, recorder)
        if any(result[key] != archived[key] for key in ("curve", "orders", "controlOrders", "strategy", "control")):
            raise ValueError(f"{phase} 复算与归档不一致，未补写归因")
        additions[phase] = cross_contributions.compare(recorder.points, archived["capital"], archived["indexCurve"])
    return additions
