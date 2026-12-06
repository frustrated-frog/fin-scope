"""Four valuation/ROE variants with an optional same-industry, same-size control."""
from collections import Counter, defaultdict, deque
from statistics import fmean, median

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


def industry_size(rows):
    available_cap = [r["cap"] for r in rows.values() if r.get("cap") is not None and r["cap"] > 0]
    cut = median(available_cap) if available_cap else None
    return {c: (r["industry"], r["cap"] > cut) for c, r in rows.items()
            if r.get("industry") and r.get("cap") is not None and r["cap"] > 0 and cut is not None}


def targets(rows, rankings):
    reference = rankings[VALUE][:20]
    buckets = industry_size(rows)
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


def exposure_distance(left, right):
    return .5 * sum(abs(left.get(k, 0.) - right.get(k, 0.)) for k in left.keys() | right.keys())


class HoldingsAudit:
    def __init__(self, reference):
        self.reference = reference
        self.daily = [{}, {}]

    def record(self, i, day, book, close, fills):
        equity = close["equity"]
        if equity <= 0 or close["stale"]:
            return
        groups = self.reference.get(book.get("crossPlan", {}).get("day"), {})
        weights = {c: p["price"] * sum(q for _, q in p["lots"]) / equity for c, p in book["positions"].items()}
        actual, target = Counter(), Counter()
        unknown = "行业或市值未知"
        for code, weight in weights.items():
            actual[groups.get(code, unknown)] += weight
        for code, weight in book.get("crossTargets", {}).items():
            target[groups.get(code, unknown)] += weight
        stock = sum(weights.values())
        actual["现金及权益"] = 1-stock
        target["现金及权益"] = 1-sum(target.values())
        self.daily[i][day] = dict(actual=actual, target=target, stocks=stock, unknown=actual[unknown], count=len(weights))

    def summary(self):
        a, b = self.daily
        days = sorted(a.keys() & b.keys())
        if not days:
            return dict(days=0)
        return dict(days=len(days), meanHoldings=fmean(a[d]["count"] for d in days),
                    stockExposure=fmean(a[d]["stocks"] for d in days),
                    controlExposure=fmean(b[d]["stocks"] for d in days),
                    unknownExposure=fmean(a[d]["unknown"] for d in days),
                    targetDrift=fmean(exposure_distance(a[d]["actual"], a[d]["target"]) for d in days),
                    peerDrift=fmean(exposure_distance(a[d]["actual"], b[d]["actual"]) for d in days))


def study(root, panel, days, capital, cadence):
    classify = quality_attribution.roe_history(panel.facts)
    decisions = {mode: {arm: {} for arm in ARMS} for mode in ("原选股范围", "行业市值配平")}
    coverage = []
    reference = {}
    prior = None
    for day, next_day in zip(days, days[1:]):
        key = period(day, cadence)
        if key == prior or not (rows := panel.rows(day)):
            continue
        prior = key
        raw, matched = targets(rows, rank(rows, day, classify))
        reference[next_day] = industry_size(rows)
        for mode, arms in zip(decisions, (raw, matched)):
            for label in ARMS:
                decisions[mode][label][day] = [arms[label], arms[VALUE]]
        coverage.append(dict(day=day, original=len(raw[VALUE]), matched=len(matched[VALUE]),
                             matchedWeight=sum(matched[VALUE].values())))
    curve = [[day, 1., 1.] for day in days]
    phases = {(mode, label): dict(curve=curve, decisions=orders) for mode, arms in decisions.items() for label, orders in arms.items()}
    attribution = {phase: HoldingsAudit(reference) for phase in phases}
    result = cross_daily_execution.evaluate(root, panel, phases, capital, target_aware=True, attribution=attribution)
    return dict(start=days[0], end=days[-1], capital=capital, coverage=coverage, unavailableDates=result["unavailableDates"],
                results={mode: {label: {**result[mode, label]["strategy"], "holdingsAudit": attribution[mode, label].summary()}
                                 for label in ARMS} for mode in decisions})
