"""Run the dynamic strategy on the book settled by the actual research matcher."""
from . import cross_daily_execution, cross_execution, cross_live, cross_screen
from .cross_panel import period


def schedule(panel, days, selection, cadence, *, fill=False):
    frames = {}
    prior = None
    for day in days:
        rows = panel.rows(day)
        if not rows:
            continue
        frames[day] = selection.shortlist(rows, day)
    selection.complete(frames, fill=fill)
    scheduled = {}
    for day, selected in frames.items():
        key = period(day, cadence)
        if key == prior or (not selected and selection.sessions[day]["candidates"]):
            continue
        prior = key
        scheduled[day] = selected
    return scheduled


def run_phase(panel, days, program, runtime, capital, selection, tape, frames, *, daily, fill):
    sample = dict(curve=[[d] for d in days], decisions={})
    warmed = set()

    def on_close(day, end, books):
        if day not in frames:
            return None
        rows = frames[day]
        raw = tape.closes(day, rows.keys()) if daily else {}
        pair, policies = [], []
        for i, book in enumerate(books):
            weights, policy = cross_live.decide_portfolio(book, rows, day, runtime, capital, end, bool(i), raw, panel)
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
    executed = cross_execution.replay(panel, sample, tape, capital, target_match=matcher, on_close=on_close)
    # The fractional chart is a projection of frozen decisions. It never drives the next signal.
    projected = cross_screen.sample(panel, days, program, runtime, capital, aligned=True,
                                    selection=selection, frozen=sample["decisions"])
    return projected, executed


def evaluate(panel, program, runtime, capital, selection, *, fill=False):
    days = [d for d in panel.days if d >= str(program.start)]
    split = len(days) - program.holdoutDays
    if split < 12:
        raise ValueError("档案日频样本无法覆盖所选开发段与留出段")
    phases = {"development": days[:split], "holdout": days[split:]}
    daily = selection.mode == "MARKET_DAILY"
    samples, execution = {}, {}
    errors = {}
    for phase, dates in phases.items():
        frames = schedule(panel, dates, selection, program.cadence, fill=fill)
        if daily:
            first_seen = {}
            for day, rows in frames.items():
                for code in rows:
                    first_seen.setdefault(code, day)
            required = {c: [d for d in dates if d >= start] for c, start in first_seen.items()}
            tape = cross_daily_execution.DailyTape(selection.root, dates, required)
        else:
            tape = cross_execution.ArchivedTape(selection.root, dates[0], dates[-1])
        samples[phase], execution[phase] = run_phase(panel, dates, program, runtime, capital, selection,
                                                     tape, frames, daily=daily, fill=fill)
        errors.update(tape.errors)
    if daily:
        execution.update(method="TDX_DAILY_OPEN_TARGET_V2", participation=cross_daily_execution.PARTICIPATION,
                         unavailableDates=errors)
    else:
        execution.update(dataErrors=errors)
    return samples["development"], samples["holdout"], execution
