"""Daily entry candidates and discretionary holding periods for paired historical replays."""
from collections import defaultdict
from datetime import date
from math import isfinite

import pandas as pd

from ..research_panel import stock_key, valid_bar
from ..research_statements import quality_factors
from . import cross_allocation
from .engine import minimum_hold_ready


def cash_change(statements, code, cutoff, industry):
    # Both trailing years use the same information cutoff, including any revisions known then.
    quarters = statements.quarters(code, cutoff, count=5)
    if len(quarters) != 5:
        return None
    current = quality_factors(quarters[:4], industry)["cash_roa_ttm"]
    previous = quality_factors(quarters[1:], industry)["cash_roa_ttm"]
    if current is not None and previous is not None:
        return current - previous
    return None


def peer_breadth(rows, frame):
    """Require both growth and price observations on the same peers before screening."""
    totals = defaultdict(lambda: [0, 0, 0])
    observations = {}
    for code, row in rows.items():
        sector = row.get("industry")
        growth, move = row.get("earnings_yoy"), row.get("relative_momentum_20")
        if not sector or sector in ("未知", "未分类") or growth is None or move is None:
            continue
        observations[code] = (growth > 0, move > 0)
        total = totals[sector]
        total[0] += 1
        total[1] += growth > 0
        total[2] += move > 0
    result = {}
    for code, row in frame.items():
        n, positive, rising = totals[row.get("industry")]
        if code in observations:
            own_growth, own_move = observations[code]
            n -= 1
            positive -= own_growth
            rising -= own_move
        if n >= 8:
            result[code] = dict(peers=n, peerGrowth=positive / n, peerRise=rising / n)
    return result


def sustained_flow(panel, day, code, flows):
    # lagged() links each session only to its consecutive predecessor. Never bridge a missing link.
    bars = panel.prices.get(stock_key(code), {})
    positive, net, turnover = 0, 0., 0.
    for _ in range(5):
        previous, value = flows.get((day, code), (None, None))
        if not previous or previous >= day or value is None or not isfinite(value):
            return None
        bar = bars.get(previous)
        if not valid_bar(bar, False) or len(bar) < 5 or not bar[4] or not isfinite(bar[4]) or bar[4] <= 0:
            return None
        positive += value > 0
        net += value
        turnover += bar[4]
        day = previous
    return dict(inflowDays=positive, flowShare=net / turnover)


COMPONENTS = {
    "GROWTH": ("earnings", "cashChange"),
    "INDUSTRY": ("peerGrowth", "peerRise"),
    "INFLOW": ("inflowDays", "flowShare"),
}


def quality_inputs(panel, day, rows, frame):
    """Close-time inputs only. Do not attach reconstructed flows to the strategy context."""
    peers = peer_breadth(rows, frame)
    snapshot = {}
    for code, row in frame.items():
        change = None
        if row.get("cash_roa_ttm") is not None:
            change = cash_change(panel.features.statements, code, day + "T15:00:00", row.get("industry"))
        values = dict(peers=None, peerGrowth=None, peerRise=None, cashChange=change)
        values.update(peers.get(code, {}))
        snapshot[code] = values
    return snapshot


def entry_metrics(panel, day, frame, flows, snapshot):
    records = {}
    for code, row in frame.items():
        values = dict(snapshot[code], earnings=row.get("earnings_yoy"))
        if values["cashChange"] is None or values["earnings"] is None:
            values["earnings"] = values["cashChange"] = None
        values.update(sustained_flow(panel, day, code, flows) or {})
        records[code] = values
    # Rank each complete pair in the original shortlist, independent of a given book's holdings.
    ranks = pd.DataFrame.from_dict(records, orient="index").rank(pct=True)
    scores = {}
    for key, columns in COMPONENTS.items():
        scores[key] = ranks.reindex(columns=columns).dropna().mean(axis=1).to_dict()
    scores["BLEND"] = pd.DataFrame(scores).dropna().mean(axis=1).to_dict()
    return scores, records


def reorder(ranked, held, scores):
    # Leave the original slots of existing positions and incomplete candidates untouched.
    places = [i for i, code in enumerate(ranked) if code not in held and code in scores]
    order = sorted(places, key=lambda i: (i / len(ranked) - scores[ranked[i]], i))
    updated = ranked.copy()
    for target, source in zip(places, order):
        updated[target] = ranked[source]
    return updated


def duration(plan, weights, positions, prices, rows, day, index5, *, extend, shorten):
    if index5 is None:
        return plan.ranked, []
    events, keep, drop = [], [], set()
    for code in plan.ranked:
        if code not in positions or code not in prices or code not in rows:
            continue
        pos = positions[code]
        week, month = rows[code].get("momentum_5"), rows[code].get("relative_momentum_20")
        if week is None or not pos["cost"] or pos.get("stale"):
            continue
        if plan.minimumHold and not minimum_hold_ready(pos, date.fromisoformat(day), plan.minimumHold):
            continue
        gain = prices[code] * sum(qty for _, qty in pos["lots"]) / pos["cost"] - 1
        if (extend and code not in weights and gain > 0 and week > max(0, index5)
                and month is not None and month > 0):
            keep.append(code)
            kind = "EXTEND"
        elif shorten and code in weights and gain < 0 and week < min(0, index5):
            drop.add(code)
            kind = "SHORTEN"
        else:
            continue
        events.append(dict(kind=kind, code=code, stock5=week, index5=index5, gain=gain))
    if not events:
        return plan.ranked, []
    # The parent can exclude a security outright. Only defer discretionary rank-based sales.
    preferred = [c for c in plan.ranked if c in positions and c in weights and c not in drop] if keep else []
    first = preferred + keep
    return first + [c for c in plan.ranked if c not in first and c not in drop], events


def adjust(plan, weights, policy, book, rows, raw, panel, day, events, *, metrics, component, extend, shorten, index5):
    held = book["positions"]
    # Do not bypass portfolio-level risk sizing or a reserve for an out-of-screen holding.
    if (weights is None or not plan.ranked or book.get("stale") or plan.exposurePolicy
            or (held.keys() - rows.keys()).intersection(plan.ranked)
            or not plan.exposure):
        return weights, policy
    prices = {c: raw[c].close for c in rows.keys() & raw.keys() if raw[c].close}

    def allocate(order):
        forecasts = plan.expectedReturns
        if forecasts is not None:
            forecasts = {c: forecasts[c] for c in order}
        alternative = plan.model_copy(update=dict(ranked=order, expectedReturns=forecasts))
        return cross_allocation.targets(alternative, book, prices, panel, day)

    ranked = plan.ranked
    if extend or shorten:
        ranked, proposals = duration(plan, weights, held, prices, rows, day, index5, extend=extend, shorten=shorten)
        if proposals:
            revised, sizing = allocate(ranked)
            if revised is None:
                return weights, policy
            for event in proposals:
                code = event["code"]
                if (code in revised) == (event["kind"] == "EXTEND"):
                    events.append(event)
            weights, policy = revised, sizing
    if not component or not metrics:
        return weights, policy
    scores, details = metrics
    order = reorder(ranked, held, scores[component])
    if order == ranked:
        return weights, policy
    revised, sizing = allocate(order)
    if revised is None:
        return weights, policy
    fields = COMPONENTS.get(component, tuple(k for pair in COMPONENTS.values() for k in pair))
    for code in sorted(revised.keys() - weights.keys() - held.keys()):
        if code in scores[component] and order.index(code) < ranked.index(code):
            values = {k: details[code][k] for k in fields}
            if "peerRise" in values:
                values["peers"] = details[code]["peers"]
            events.append(dict(kind="PICK", code=code, beforeRank=ranked.index(code) + 1,
                               afterRank=order.index(code) + 1, **values))
    return revised, sizing
