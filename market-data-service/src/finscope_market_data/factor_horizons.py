"""Form ranks before the entry open and measure complete forward open-to-close windows."""
from collections import defaultdict
from datetime import date
from statistics import fmean

from scipy.stats import rankdata

from .forecast.trading_calendar import previous_session
from .research_fundamentals import FUNDAMENTALS, daily_facts

HORIZONS = (1, 5, 20)


def buckets(items):
    if len(items) < 3 or len({v for _, v in items}) < 2:
        return {}
    ranks = rankdata([v for _, v in items])
    return {key: int(3 * (r - .5) / len(items)) for (key, _), r in zip(items, ranks)}


def forward(panel, key, index):
    day = panel.dates[index]
    value = panel.intraday.get(key, {}).get(day)
    if value is None:
        return {}
    result = {1: value}
    cumulative = 1 + value
    previous = day
    series = panel.returns.get(key, {})
    for horizon in range(2, min(20, len(panel.dates) - index) + 1):
        stamp = panel.dates[index + horizon - 1]
        if stamp not in series or panel.aligned.get(stamp) != previous:
            break
        cumulative *= 1 + series[stamp]
        if horizon in HORIZONS:
            result[horizon] = cumulative - 1
        previous = stamp
    return result


def study(panel, query):
    summaries = {rank: {h: [[], [], []] for h in HORIZONS} for rank in ("POOL", "INDUSTRY")}
    counts = {rank: {h: [0, 0, 0] for h in HORIZONS} for rank in summaries}
    timeline = []
    fundamental = query.feature in {key for key, _, _ in FUNDAMENTALS}
    for index, day in enumerate(panel.dates):
        member = panel.memberships.get(day)
        if member is None:
            continue
        rows = member[2]
        previous = panel.aligned.get(day) or str(previous_session(date.fromisoformat(day)))
        items, industries = [], defaultdict(list)
        for key, industry, facts, _ in daily_facts(panel.fundamentals, rows, previous, day + "T09:30:00"):
            val = facts.get(query.feature) if fundamental else rows[key]["values"].get(query.feature)
            if val is not None:
                items.append((key, val))
                if industry:
                    industries[industry].append((key, val))
        ranks = {"POOL": buckets(items), "INDUSTRY": {}}
        for group in industries.values():
            ranks["INDUSTRY"].update(buckets(group))
        market = forward(panel, panel.benchmark, index)
        returns = {key: forward(panel, key, index) for key in ranks["POOL"]}
        for mode, groups in ranks.items():
            for horizon in HORIZONS:
                legs = [[], [], []]
                if horizon in market:
                    for key, bucket in groups.items():
                        value = returns.get(key, {}).get(horizon)
                        if value is not None:
                            legs[bucket].append(value - market[horizon])
                means = [fmean(v) if v else None for v in legs]
                for i, mean in enumerate(means):
                    if mean is not None:
                        summaries[mode][horizon][i].append(mean)
                        counts[mode][horizon][i] += len(legs[i])
                if mode == query.ranking and horizon == query.horizon:
                    timeline.append(dict(day=day, groups=means, n=[len(v) for v in legs],
                                         spread=means[2]-means[0] if None not in (means[0], means[2]) else None))
    comparisons = {mode: {h: [dict(mean=fmean(v) if v else None, days=len(v), n=n)
                               for v, n in zip(groups, counts[mode][h])] for h, groups in horizons.items()}
                   for mode, horizons in summaries.items()}
    return dict(comparisons=comparisons, timeline=timeline)


def snapshot(panel, query):
    limit = str(query.snapshotDay or query.end)
    day = next((d for d in reversed(panel.dates) if d <= limit), None)
    at = min(panel.cutoff.replace(tzinfo=None).isoformat(), (day or limit) + "T23:59:59.999999")
    sample = next((s for s in reversed(panel.slices) if s[0].replace(tzinfo=None).isoformat() <= at), None)
    if sample and query.universe == "VALUATION" and not query.poolDay and sample[1] != day:
        sample = None
    fields = [{"key": key, "label": label, "unit": unit, "count": 0} for key, label, unit in FUNDAMENTALS]
    rows = []
    if day and sample:
        members = sample[2]
        for key, industry, facts, report in daily_facts(panel.fundamentals, members, day, at):
            for field in fields:
                if facts[field["key"]] is not None:
                    field["count"] += 1
            row = members[key]
            rows.append(dict(code=row["code"], name=row["name"], industry=industry, values=facts,
                             technicalDay=row.get("technicalDay"), momentum=row["values"].get("relative_momentum_20"),
                             period=report["period"] if report else None, notice=report["notice"] if report else None,
                             revision=report["effective"][:10] if report else None))
    return dict(day=day, sourceDay=sample[1] if sample else None, fields=fields, rows=rows)
