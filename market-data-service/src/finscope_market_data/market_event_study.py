"""Market-adjusted returns around recorded market events and dated corporate releases."""
import json
from datetime import date, datetime
from statistics import fmean

from .discovery.daily_matrix import local
from .forecast.trading_calendar import next_session
from .research_panel import stock_key


def market_events(directory, panel, kind, covered):
    available = set(panel.dates)
    for path in sorted(directory.glob("????-??-??.json")):
        day = path.stem
        if day not in available:
            continue
        archive = json.loads(path.read_bytes())
        if (archive.get("status") != "COMPLETE" or archive.get("as_of_date") != day
                or local(datetime.fromisoformat(archive["retrieved_at"])) > panel.cutoff):
            continue
        covered.add(day)
        seen = set()
        for row in archive["members"]:
            if kind in row["sources"] and row["code"] not in seen:
                seen.add(row["code"])
                yield day, row


def earnings_events(panel, direction, covered):
    seen = set()
    valid = set(panel.dates)
    for record in panel.fundamentals.versions:
        identity = record["code"], record["period"]
        if identity in seen:
            continue
        seen.add(identity)
        reaction = next_session(date.fromisoformat(record["notice"]))
        if reaction is None or str(reaction) not in valid:
            continue
        day = str(reaction)
        covered.add(day)
        # A later restatement cannot classify the original announcement.
        known = record["effective"] < day + "T09:30:00"
        profit = record["profit"] if known else None
        if direction == "GROWTH" and (profit is None or profit <= 0):
            continue
        if direction == "DECLINE" and (profit is None or profit >= 0):
            continue
        yield day, dict(name=record["name"], code=record["code"], period=record["period"],
                        notice=record["notice"], profit=profit)


def analyze_events(directory, panel, kind, radius, earnings="ALL"):
    positions = {day: i for i, day in enumerate(panel.dates)}
    observations, covered = [], set()
    eligible = 0
    benchmark = panel.returns.get(panel.benchmark, {})
    events = earnings_events(panel, earnings, covered) if kind == "EARNINGS" else market_events(directory, panel, kind, covered)
    for day, row in events:
        key = stock_key(row["code"])
        membership = panel.memberships.get(day)
        if not membership or key not in membership[2]:
            continue
        eligible += 1
        i = positions[day]
        window = panel.dates[max(0, i - radius):i + radius + 1]
        prices = panel.returns.get(key, {})
        if (len(window) != 2 * radius + 1 or any(d not in prices or d not in benchmark for d in window)
                or any(panel.aligned.get(right) != left for left, right in zip(window, window[1:]))):
            continue
        abnormal = [prices[d] - benchmark[d] for d in window]
        detail = {k: row[k] for k in ("period", "notice", "profit") if k in row}
        observations.append(dict(day=day, code=row["code"], name=row.get("name") or membership[2][key]["name"],
                                 ar=abnormal, car=sum(abnormal), **detail))
    curve = []
    cumulative = 0.
    if observations:
        for i, offset in enumerate(range(-radius, radius + 1)):
            average = fmean(row["ar"][i] for row in observations)
            cumulative += average
            curve.append(dict(offset=offset, aar=average, caar=cumulative))
    return dict(covered=sorted(covered), eligible=eligible, curve=curve, observations=sorted(observations, key=lambda r: r["day"]))
