"""Four valuation/ROE variants with an optional same-industry, same-size control."""
from collections import defaultdict, deque
from statistics import median

from scipy.stats import rankdata

from . import cross_daily_execution, quality_attribution
from .cross_panel import period


VALUE = "纯价值"
ARMS = (VALUE, "仅要求 ROE 为正", "ROE 连续排序", "两期 ROE 均为正")


def percentiles(values):
    return dict(zip(values, (rankdata(list(values.values()))-1)/max(1, len(values)-1)))


def rank(rows, day, classify):
    eligible = [code for code, row in rows.items()
                if all(row.get(key) is not None for key in ("pb", "roe", "revenue")) and row["pb"] > 0]
    pool = sorted(eligible, key=lambda c: (rows[c]["pb"], c))[:(len(eligible)+1)//2]
    value = percentiles({code: -rows[code]["pb"] for code in pool})
    roe = percentiles({code: rows[code]["roe"] for code in pool})
    return {
        VALUE: pool,
        ARMS[1]: [c for c in pool if rows[c]["roe"] > 0],
        ARMS[2]: sorted(pool, key=lambda code: (-(value[code]+roe[code]), code)),
        ARMS[3]: [c for c in pool if classify(c, day) == "两期 ROE 均为正"],
    }


def targets(rows, rankings):
    reference = rankings[VALUE][:20]
    available_cap = [r["cap"] for r in rows.values() if r.get("cap") is not None and r["cap"] > 0]
    cut = median(available_cap) if available_cap else None
    buckets = {c: (r["industry"], r["cap"] > cut) for c, r in rows.items()
               if r.get("industry") and r.get("cap") is not None and r["cap"] > 0 and cut is not None}
    normalizer = len(reference)*(len(reference)+1)/2
    weights = [0.999999999999*(len(reference)-i)/normalizer for i, _ in enumerate(reference)]
    raw = {label: dict(zip(rankings[label][:20], weights)) for label in ARMS}
    queues = {label: defaultdict(deque) for label in ARMS}
    for label in ARMS:
        for code in rankings[label]:
            if code in buckets:
                queues[label][buckets[code]].append(code)
    matched = {label: {} for label in ARMS}
    for code, weight in zip(reference, weights):
        bucket = buckets.get(code)
        if bucket is None or not all(queue.get(bucket) for queue in queues.values()):
            continue
        for label, queue in queues.items():
            matched[label][queue[bucket].popleft()] = weight
    return raw, matched


def study(root, panel, days, capital, cadence):
    classify = quality_attribution.roe_history(panel.facts)
    decisions = {mode: {arm: {} for arm in ARMS} for mode in ("原选股范围", "行业市值配平")}
    coverage = []
    prior = None
    for day in days[:-1]:
        key = period(day, cadence)
        if key == prior or not (rows := panel.rows(day)):
            continue
        prior = key
        raw, matched = targets(rows, rank(rows, day, classify))
        for mode, arms in zip(decisions, (raw, matched)):
            for label in ARMS:
                decisions[mode][label][day] = [arms[label], arms[VALUE]]
        coverage.append(dict(day=day, original=len(raw[VALUE]), matched=len(matched[VALUE]),
                             matchedWeight=sum(matched[VALUE].values())))
    curve = [[day, 1., 1.] for day in days]
    phases = {(mode, label): dict(curve=curve, decisions=orders) for mode, arms in decisions.items() for label, orders in arms.items()}
    result = cross_daily_execution.evaluate(root, panel, phases, capital, target_aware=True)
    return dict(start=days[0], end=days[-1], capital=capital, coverage=coverage, unavailableDates=result["unavailableDates"],
                results={mode: {label: result[mode, label]["strategy"] for label in ARMS} for mode in decisions})
