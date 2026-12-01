"""Market-adjusted event returns. Each cohort uses one complete, common trading window."""
import json
from datetime import datetime
from statistics import fmean

from .discovery.daily_matrix import local
from .research_panel import stock_key


def analyze_events(directory, panel, kind, radius):
    offsets = list(range(-radius, radius + 1))
    positions = {day: i for i, day in enumerate(panel.dates)}
    observations, covered = [], []
    eligible = 0
    benchmark = panel.returns.get(panel.benchmark, {})
    for path in sorted(directory.glob("????-??-??.json")):
        day = path.stem
        if day not in positions:
            continue
        archive = json.loads(path.read_bytes())
        if (archive.get("status") != "COMPLETE" or archive.get("as_of_date") != day
                or local(datetime.fromisoformat(archive["retrieved_at"])) > panel.cutoff):
            continue
        covered.append(day)
        membership = panel.memberships.get(day)
        if membership is None:
            continue
        i = positions[day]
        window = panel.dates[max(0, i - radius):i + radius + 1]
        seen = set()
        for row in archive["members"]:
            key = stock_key(row["code"])
            if kind not in row["sources"] or key not in membership[2] or key in seen:
                continue
            seen.add(key)
            eligible += 1
            prices = panel.returns.get(key, {})
            if (len(window) != len(offsets) or any(d not in prices or d not in benchmark for d in window)
                    or any(panel.aligned.get(right) != left for left, right in zip(window, window[1:]))):
                continue
            abnormal = [prices[d] - benchmark[d] for d in window]
            observations.append(dict(day=day, code=row["code"], name=row.get("name") or membership[2][key]["name"],
                                     ar=abnormal, car=sum(abnormal)))
    curve = []
    cumulative = 0.
    if observations:
        for i, offset in enumerate(offsets):
            average = fmean(row["ar"][i] for row in observations)
            cumulative += average
            curve.append(dict(offset=offset, aar=average, caar=cumulative))
    return dict(covered=covered, eligible=eligible, curve=curve, observations=observations)
