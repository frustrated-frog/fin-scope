"""Cross-sectional, distributional and time-series statistics over a shared daily stock panel."""
from math import sqrt
from statistics import fmean, stdev

import numpy as np
from scipy.stats import rankdata

from .discovery.daily_matrix import FEATURES
from .financial_statistics import pearson
from .market_event_study import analyze_events
from .portfolio_statistics import TRADING_YEAR
from .research_panel import build_panel


def correlations(slices):
    keys = [key for key, _, _ in FEATURES]
    pairs = {}
    for i, left in enumerate(keys):
        for right in keys[i:]:
            values = []
            for _, _, rows in slices:
                matched = [(r["values"][left], r["values"][right]) for r in rows.values()
                           if r["values"][left] is not None and r["values"][right] is not None]
                if len(matched) >= 3:
                    a, b = zip(*matched)
                    rho = pearson(rankdata(a), rankdata(b))
                    if rho is not None:
                        values.append(rho)
            pairs[left, right] = pairs[right, left] = dict(rho=fmean(values) if values else None, n=len(values))
    return [[pairs[a, b] for b in keys] for a in keys]


def quantiles(rows, field):
    items = [(code, r["values"][field]) for code, r in rows.items() if r["values"][field] is not None]
    if len(items) < 3 or len({value for _, value in items}) < 2:
        return {}
    labels = rankdata([value for _, value in items])
    return {item[0]: int(3 * (rank - .5) / len(items)) for item, rank in zip(items, labels)}


def analyze(root, store, request, now):
    panel = build_panel(root, store, request, now)
    groups = [[], [], []]
    counts = [0, 0, 0]
    series, sample, observed = [], [], set()
    group_index = {}
    history = []
    attempted = 0
    prev = None
    for day in panel.dates:
        member = panel.memberships.get(day)
        rows = member[2] if member else {}
        attempted += len(rows)
        daily = []
        buckets = [[], [], []]
        if member and member[1] not in group_index:
            group_index[member[1]] = quantiles(rows, request.feature)
        ranks = group_index[member[1]] if member else {}
        reference = panel.returns.get(panel.benchmark, {}).get(day)
        intraday_ref = panel.intraday.get(panel.benchmark, {}).get(day)
        for key in rows:
            value = panel.returns.get(key, {}).get(day)
            if value is not None and reference is not None:
                daily.append(value)
                sample.append(value - reference)
                observed.add(key)
            oc = panel.intraday.get(key, {}).get(day)
            if key in ranks and oc is not None and intraday_ref is not None:
                buckets[ranks[key]].append(oc - intraday_ref)
        for i, bucket in enumerate(buckets):
            if bucket:
                groups[i].append(fmean(bucket))
                counts[i] += len(bucket)
        mean = fmean(daily) if daily else None
        if mean is None or panel.aligned.get(day) != prev:
            history = []
        if mean is not None:
            history.append(mean)
        rolling = stdev(history[-request.window:]) * sqrt(TRADING_YEAR) if len(history) >= request.window else None
        series.append(dict(day=day, pool=mean, benchmark=reference, volatility=rolling,
                           n=len(daily), eligible=len(rows), sourceDay=member[1] if member else None))
        prev = day
    bins = np.histogram(sample, bins=[-np.inf, -.03, -.01, 0., .01, .03, np.inf])[0]
    dist = dict(n=len(sample), bins=bins.tolist(), mean=fmean(sample) if sample else None,
                quantiles=np.quantile(sample, [.05, .5, .95]).tolist() if sample else [None] * 3)
    active = {r["sourceDay"] for r in series if r["sourceDay"]}
    # Include in-period closes even when the next opening is outside the request.
    snapshots = [item for item in panel.slices if item[1] in active or item[1] >= request.start.isoformat()]
    return dict(start=request.start, end=request.end, benchmark=request.benchmark,
                fields=[dict(key=k, label=label, unit=unit) for k, label, unit in FEATURES],
                days=len([r for r in series if r["n"]]), stocks=len(observed), eligible=attempted,
                archiveDays=[x[1] for x in snapshots], series=series, distribution=dist,
                correlations=correlations(snapshots),
                groups=[dict(mean=fmean(values) if values else None, n=n, days=len(values))
                        for values, n in zip(groups, counts)],
                events=analyze_events(root / "discovery-events", panel, request.event, request.radius))
