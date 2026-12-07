"""Compare exit windows for a frozen cross-section without reranking on future coverage."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import fmean

from pydantic import BaseModel, Field, model_validator

from ..forecast.trading_calendar import next_session
from ..overnight.engine import expected_times
from . import signal_diagnostics
from .cross_targets import lot
from .engine import MIN_COMMISSION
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
            if not getattr(bar, "actionsVerified", False):
                unverified.add(day)
            if getattr(bar, "actions", ()):
                actions.add(day)
        for day, scores in candidates.items():
            if code not in scores or day in unverified:
                continue
            entry = sessions.get(day, {}).get(entry_clock)
            if not has_capacity(entry, lot(code)) or getattr(entry, "actions", ()):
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


class FactorWindowStudy(BaseModel):
    factor: str = Field(min_length=1, max_length=120)
    signal_clock: str = "14:45"
    top: int = Field(default=3, ge=1, le=48)
    capital_fraction: float | None = Field(default=None, gt=0, le=1, allow_inf_nan=False)
    exit_days: list[int] = Field(default_factory=lambda: [1, 2, 3], min_length=1, max_length=6)

    @property
    def entry_clock(self):
        return (datetime.strptime(self.signal_clock, "%H:%M") + timedelta(minutes=10)).strftime("%H:%M")

    @model_validator(mode="after")
    def check_terms(self):
        clocks = expected_times("15:00")
        if self.signal_clock not in clocks or self.entry_clock not in clocks:
            raise ValueError("信号时点与十分钟后的撮合窗口须在同一交易时段")
        if not all(1 <= day <= 20 for day in self.exit_days) or len(set(self.exit_days)) != len(self.exit_days):
            raise ValueError("退出期限须为不重复的 1 至 20 个交易日")
        if self.capital_fraction is not None and self.top * self.capital_fraction > 1 + 1e-9:
            raise ValueError("前列候选的合计预算不能超过本金")
        return self

    def evaluate(self, panel, observations, capital):
        budget = capital * (self.capital_fraction or 1 / self.top)
        eligible = {code: {bar.observed_at for bar in bars if bar.observed_at.strftime("%H:%M") == self.signal_clock
                          and getattr(bar, "actionsVerified", False) and bar.close * lot(code) + MIN_COMMISSION <= budget}
                    for code, bars in panel.items()}
        candidates = {}
        for at, factors in observations:
            if at.strftime("%H:%M") == self.signal_clock and self.factor in factors:
                scores = {code: score for code, score in factors[self.factor].items() if at in eligible.get(code, ())}
                if scores:
                    candidates[at.date()] = scores
        windows = [*TAIL_WINDOWS[:3]] if 1 in self.exit_days else []
        for day in sorted(self.exit_days):
            windows.append(ExitWindow("次日收盘" if day == 1 else f"第 {day} 日收盘", day, "15:00", True))
        return dict(terms=self.model_dump(), **compare(panel, candidates, budget, slots=self.top,
                                                       entry_clock=self.entry_clock, windows=windows))
