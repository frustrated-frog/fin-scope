"""Test next-session exits using the entry day's recorded opening recovery."""
from pathlib import Path

from .alpha_daily import get
from .alpha_research_accounts import FrozenNews, RISK_STOP, historical, inputs
from .alpha_trials import SPLIT, START


def morning_return(sessions, code, entry):
    opening = closing = None
    for time, first, _, _, last, _ in sessions.days(code).get(entry, []):
        if time == "09:35":
            opening = first
        elif time == "10:00":
            closing = last
    return closing / opening - 1 if opening and closing else None


def early_exit(days, sessions, unchanged, *, cut_failed, extend_repaired):
    sequence = {day: i for i, day in enumerate(days)}
    observed = {}

    def exit_on(day, code, position):
        if unchanged and unchanged(day, code, position):
            return True
        entry = min(date for date, quantity in position["lots"] if quantity)
        age = sequence[day] - sequence[entry]
        if age < 1:
            return False
        key = (code, entry)
        if key not in observed:
            observed[key] = morning_return(sessions, code, entry)
        change = observed[key]
        if cut_failed and age == 1 and change is not None and change <= 0:
            return True
        return extend_repaired and age >= 2 and (change is None or change <= 0)

    return exit_on, observed


def study(root, panel, tape, sessions, end):
    source = Path(get(root / "alpha-news-source.json")["path"])
    news = FrozenNews(root, source, panel.days[panel.days.index(START)-6], end)
    ranks, weak, _ = inputs(root, panel, news)
    expected = get(root / "alpha-policy-history-v1.json")["results"]
    arms = {}
    for phase, days in (("开发", [d for d in panel.groups if d < SPLIT]), ("检验", [d for d in panel.groups if d >= SPLIT])):
        batch = {}
        for label, cut, extend in (("V1 原版", False, False), ("未修复次日退出", True, False),
                                   ("已修复延长一日", False, True), ("按早盘修复分流", True, True)):
            rule, observed = early_exit(days, sessions, weak["rev2"], cut_failed=cut, extend_repaired=extend)
            replay = historical(panel, tape, days, ranks["rev2"], "rev2", 10000, 3 if extend else 2, RISK_STOP,
                                rule if cut or extend else weak["rev2"], halt_at=.10)
            if not cut and not extend:
                original = next(r for r in expected[phase] if r["key"] == "rev2")
                if replay["curve"] != original["curve"] or replay["fees"] != original["fees"]:
                    raise ValueError("A06 V1 原版没有复现")
            batch[label] = {k: replay[k] for k in ("net", "dd", "fees", "fills", "excess", "issues")}
            batch[label].update(morningObserved=sum(v is not None for v in observed.values()),
                                morningMissing=sum(v is None for v in observed.values()))
        arms[phase] = dict(start=days[0], end=days[-1], results=batch)
    return arms
