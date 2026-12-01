"""Form ranks before the entry open and measure complete forward open-to-close windows."""
from datetime import date
from statistics import fmean

from scipy.stats import rankdata

from .forecast.trading_calendar import previous_session
from .factor_evaluation import FactorDiagnostics, scores
from .research_features import FIELDS, TECHNICAL
from .research_fundamentals import FUNDAMENTALS
import pandas as pd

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
    diagnostics = FactorDiagnostics([k for k, _, _ in FIELDS])
    for index, day in enumerate(panel.dates):
        member = panel.memberships.get(day)
        if member is None:
            diagnostics.unavailable(day)
            continue
        rows = member[2]
        previous = panel.aligned.get(day) or str(previous_session(date.fromisoformat(day)))
        frame, _ = panel.features.frame(rows, previous, day + "T09:30:00")
        values = scores(frame, query.feature, query.preprocess)
        ranks = {"POOL": buckets(list(values.items())), "INDUSTRY": {}}
        for _, group in values.groupby(frame.industry):
            ranks["INDUSTRY"].update(buckets(list(group.items())))
        market = forward(panel, panel.benchmark, index)
        returns = {key: forward(panel, key, index) for key in values.index}
        selected_legs = {}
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
                if mode == query.ranking:
                    selected_legs[horizon] = legs
        diagnostics.add(day, panel.aligned.get(day), frame, values, ranks[query.ranking], returns,
                        query, selected_legs, market)
    comparisons = {mode: {h: [dict(mean=fmean(v) if v else None, days=len(v), n=n)
                               for v, n in zip(groups, counts[mode][h])] for h, groups in horizons.items()}
                   for mode, horizons in summaries.items()}
    return dict(comparisons=comparisons, **diagnostics.result())


def snapshot(panel, query):
    limit = str(query.snapshotDay or query.end)
    day = next((d for d in reversed(panel.dates) if d <= limit), None)
    at = min(panel.cutoff.replace(tzinfo=None).isoformat(), (day or limit) + "T23:59:59.999999")
    sample = next((s for s in reversed(panel.slices) if s[0].replace(tzinfo=None).isoformat() <= at), None)
    if sample and query.universe == "VALUATION" and not query.poolDay and sample[1] != day:
        sample = None
    fields = [{"key": key, "label": label, "unit": unit, "count": 0} for key, label, unit in (*FUNDAMENTALS, *TECHNICAL)]
    rows = []
    if day and sample:
        members = sample[2]
        frame, reports = panel.features.frame(members, day, at)
        for field in fields:
            field["count"] = int(frame[field["key"]].count())
        for (key, observations), report in zip(frame.iterrows(), reports):
            facts = {field["key"]: float(observations[field["key"]]) if pd.notna(observations[field["key"]]) else None for field in fields}
            row = members[key]
            rows.append(dict(code=row["code"], name=row["name"], industry=observations.industry if pd.notna(observations.industry) else None, values=facts,
                             technicalDay=day if any(facts[k] is not None for k, _, _ in TECHNICAL) else None,
                             momentum=facts["relative_momentum_20"],
                             period=report["period"] if report else None, notice=report["notice"] if report else None,
                             revision=report["effective"][:10] if report else None))
    return dict(day=day, sourceDay=sample[1] if sample else None, fields=fields, rows=rows)
