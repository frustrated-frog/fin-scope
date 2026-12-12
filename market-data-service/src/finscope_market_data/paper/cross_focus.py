"""Daily research overlays for prices paid, marginal exposure and position concentration."""
from collections import defaultdict
from datetime import date
from math import isfinite
from statistics import median

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..research_panel import stock_key
from . import cross_targets
from .cross_timing import Regime
from .engine import minimum_hold_ready, one_lot_cost


def valuations(rows, frame):
    """Positive trailing PE, relative to other same-day stocks before screening."""
    sectors = defaultdict(dict)
    for code, row in rows.items():
        sector, pe = row.get("industry"), row.get("pe")
        if sector and sector not in ("未知", "未分类") and pe is not None and isfinite(pe) and pe > 0:
            sectors[sector][code] = pe
    result = {}
    for code, row in frame.items():
        sector = row.get("industry")
        group = sectors.get(sector, {})
        if code not in group or len(group) < 9:
            continue
        reference = median(pe for other, pe in group.items() if code != other)
        result[code] = dict(industry=sector, pe=group[code], medianPe=reference, peers=len(group) - 1)
    return result


def value_scores(prices, earnings=None):
    # The relative valuation term is bounded, so it cannot erase a large growth advantage.
    scores = {}
    for code, item in prices.items():
        if earnings is not None and code not in earnings:
            continue
        value = item["medianPe"] / (item["pe"] + item["medianPe"])
        if earnings is None:
            scores[code] = dict(item, score=value)
        else:
            growth = earnings[code]
            scores[code] = dict(item, **growth, score=growth["growing"] + growth["streak"] + 2 * value)
    return scores


def recovery_start(market, day, carry):
    """After a broad rebound, allow up to two more consecutive weak closes at full budget."""
    if market[day].regime != Regime.WEAK:
        return None
    latest = sorted((d for d in market if d <= day), reverse=True)[:3 if carry else 1]
    for i, stamp in enumerate(latest):
        if i and not consecutive_observed_sessions(date.fromisoformat(stamp), date.fromisoformat(latest[i-1])):
            break
        if market[stamp].regime != Regime.WEAK:
            break
        if market[stamp].rebound:
            return stamp
    return None


def settled_weights(book):
    if book.get("stale") or book["equity"] <= 0:
        return None
    return {c: pos["price"] * sum(q for _, q in pos["lots"]) / book["equity"]
            for c, pos in book["positions"].items()}


def concentration(panel, day, book):
    weights = settled_weights(book)
    if weights is None:
        return None
    if not weights:
        return dict(count=0, largest=0.)
    code = max(sorted(weights), key=weights.get)
    name = panel.members.get(day, {}).get(stock_key(code), {}).get("name")
    return dict(count=len(weights), largest=weights[code], code=code, name=name)


def marginal_budget(weights, book, market, day, events, *, carry):
    actual = settled_weights(book)
    if actual is None:
        return weights, None
    rebound = recovery_start(market, day, carry)
    scale = .75 if market[day].regime == Regime.WEAK and not rebound else 1.
    additions = {c: max(0., w - actual.get(c, 0.)) for c, w in weights.items()}
    adjusted = {c: w - additions[c] * (1 - scale) for c, w in weights.items()}
    events.append(dict(kind="BUDGET", code="", scale=scale, newOnly=False, additions=sum(additions.values()),
                       recoveryStart=rebound, base=sum(weights.values()), target=sum(adjusted.values())))
    return adjusted, scale


def tilt_winner(plan, weights, policy, book, rows, raw, day, state, events):
    """Shift budget from the lowest ranked seat to a profitable leading incumbent."""
    if (not plan or not policy or not policy.get("method") or plan.exposurePolicy or plan.expectedReturns
            or state.index20 is None or book.get("stale") or book["equity"] <= 0 or len(weights) < 2):
        return weights
    ranked = [c for c in plan.ranked if c in weights]
    held = book["positions"]
    if len(ranked) != len(weights) or ranked[0] not in held:
        return weights
    best, last = ranked[0], ranked[-1]
    strength = rows.get(best, {}).get("relative_momentum_20")
    if strength is None or not isfinite(strength) or strength <= max(0., state.index20):
        return weights
    prices = {c: raw[c].close for c in weights.keys() | held.keys()
              if c in raw and raw[c].close and isfinite(raw[c].close) and raw[c].close > 0}
    if (weights.keys() | held.keys()) - prices.keys():
        return weights
    pos = held[best]
    shares = sum(q for _, q in pos["lots"])
    if pos["cost"] <= 0 or shares * prices[best] <= pos["cost"]:
        return weights
    event = dict(kind="WINNER_WAIT", code=best, donor=last, momentum=strength,
                 gain=shares * prices[best] / pos["cost"] - 1, original=weights[best])
    events.append(event)
    if last in held and not minimum_hold_ready(held[last], date.fromisoformat(day), plan.minimumHold):
        event["reason"] = "末位持仓未满最低期限"
        return weights
    cap = min(plan.maxWeight, policy["maxWeight"], .45)
    minimum = one_lot_cost(last, prices[last]) / book["equity"]
    shift = min(.10, cap - weights[best], weights[last] - minimum)
    if shift <= 1e-10:
        event["reason"] = "达到单股上限或末位不足一手"
        return weights
    proposed = dict(weights)
    proposed[best] += shift
    proposed[last] -= shift
    preview = dict(book, crossAllocation=policy, crossReduceOnly=[])
    _, before = cross_targets.allocations(preview, weights, prices)
    _, after = cross_targets.allocations(preview, proposed, prices)
    if (after[best] <= max(shares, before[best]) or after[best] * prices[best] > cap * book["equity"] + 1e-8
            or not after[last] or any(before[c] != after[c] for c in weights if c not in (best, last))):
        event["reason"] = "整手预估未能加仓或会挤占其他持仓"
        return weights
    policy["entryCap"] = (best, cap)
    event.update(kind="WINNER", weight=proposed[best], shift=shift, extra=after[best] - shares)
    return proposed
