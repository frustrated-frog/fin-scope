"""Compare exit windows for a frozen cross-section without reranking on future coverage."""
from collections import defaultdict
from dataclasses import dataclass
from statistics import fmean

from ..forecast.trading_calendar import next_session
from . import signal_diagnostics
from .cross_targets import lot
from .return_targets import has_capacity
from .tail_model import target_at_exit


@dataclass(frozen=True)
class ExitWindow:
    label: str
    sessions: int
    bar_end: str
    mark_at_close: bool = False


TAIL_WINDOWS = (
    ExitWindow("次日开盘", 1, "09:35"), ExitWindow("次日 09:40", 1, "09:45"),
    ExitWindow("次日 10:00", 1, "10:05"), ExitWindow("次日收盘", 1, "15:00", True),
    ExitWindow("第 2 日收盘", 2, "15:00", True), ExitWindow("第 3 日收盘", 3, "15:00", True),
)


def outcomes(panel, candidates, budget, windows, entry_clock):
    results = {window.label: {} for window in windows}
    for code, bars in panel.items():
        sessions = defaultdict(dict)
        unverified, actions = set(), set()
        for bar in bars:
            day = bar.observed_at.date()
            sessions[day][bar.observed_at.strftime("%H:%M")] = bar
            if not bar.actionsVerified:
                unverified.add(day)
            if bar.actions:
                actions.add(day)
        for day, scores in candidates.items():
            if code not in scores or day in unverified:
                continue
            entry = sessions.get(day, {}).get(entry_clock)
            if not has_capacity(entry, lot(code)) or entry.actions:
                continue
            future = []
            date = day
            for _ in range(max(w.sessions for w in windows)):
                date = next_session(date)
                if date not in sessions or date in unverified or date in actions:
                    break
                future.append(date)
            for window in windows:
                if len(future) < window.sessions:
                    continue
                quotes = sessions[future[window.sessions - 1]]
                exit_bar = quotes.get(window.bar_end)
                if exit_bar is None:
                    continue
                fill = target_at_exit(code, entry, exit_bar, budget)
                if fill is None:
                    continue
                mark = exit_bar.close if window.mark_at_close else exit_bar.open
                opening = quotes.get("09:35")
                results[window.label][day, code] = dict(gross=mark / entry.open - 1,
                    net=fill["target"], unsold=fill["unsold"], session=mark / opening.open - 1 if opening else None)
    return results


def summarize(candidates, ranked, measured):
    daily = []
    groups = {}
    count = unsold = 0
    for day, scores in candidates.items():
        pool = {code: measured[day, code] for code in scores if (day, code) in measured}
        selected = [pool[code] for code in ranked[day] if code in pool]
        groups[day.isoformat()] = [(code, scores[code], r["net"]) for code, r in pool.items()]
        if not selected:
            continue
        count += len(selected)
        unsold += sum(r["unsold"] > 0 for r in selected)
        net = fmean(r["net"] for r in selected)
        intraday = [r["session"] for r in selected if r["session"] is not None]
        daily.append(dict(gross=fmean(r["gross"] for r in selected), net=net,
                          poolExcess=net - fmean(r["net"] for r in pool.values()),
                          session=fmean(intraday) if intraday else None))
    stats = signal_diagnostics.compare(groups)
    metrics = {}
    for key in ("gross", "net", "poolExcess", "session"):
        values = [r[key] for r in daily if r[key] is not None]
        metrics[key] = fmean(values) if values else None
    return dict(days=len(daily), measured=count, withUnsold=unsold, rankIC=stats["rankIC"], icDays=stats["days"], **metrics)


def compare(panel, candidates, budget, *, slots, entry_clock, windows):
    """candidates maps signal date to scores available before sending the entry order."""
    ranked = {day: sorted(scores, key=lambda code: (-scores[code], code))[:slots] for day, scores in candidates.items()}
    results = outcomes(panel, candidates, budget, windows, entry_clock)
    common = set.intersection(*(set(rows) for rows in results.values()))
    rows = [dict(label=label, available=summarize(candidates, ranked, measured),
                 common=summarize(candidates, ranked, {k: measured[k] for k in common}))
            for label, measured in results.items()]
    return dict(signalDays=len(ranked), selected=sum(map(len, ranked.values())), budget=budget, rows=rows)
