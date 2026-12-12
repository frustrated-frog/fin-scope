"""Compare one discretionary replacement at the close, before the next open is known."""
from datetime import date
from math import isfinite

from . import cross_allocation, cross_targets
from .engine import minimum_hold_ready


def rotation_cost(book, targets, policy, prices, old, new):
    """Price the whole proposed rebalance, including changes to the remaining positions."""
    preview = dict(book, crossAllocation=policy, crossReduceOnly=[])
    held, requested = cross_targets.allocations(preview, targets, prices)
    if not all(requested.get(code) for code in targets):
        return None
    principal = min(held[old] * prices[old], requested[new] * prices[new])
    if principal <= 0:
        return None
    fees = sum(cross_targets.adjustment_cost(held.get(c, 0), requested.get(c, 0), prices[c])
               for c in sorted(held.keys() | requested.keys()))
    return fees / principal


def compare(plan, weights, policy, book, rows, raw, panel, day, signals):
    """Respect mandatory exits, locked lots and any explicit expected-return policy."""
    held = book["positions"]
    if (not weights or not plan or plan.expectedReturns or plan.exposurePolicy or book.get("stale")
            or len(held) != plan.slots or weights.keys() != held.keys()):
        return weights, policy
    ranks = {code: rank for rank, code in enumerate(plan.ranked, 1)}
    prices = {code: quote.close for code, quote in raw.items() if quote.close and
              isfinite(quote.close) and quote.close > 0}
    if not held.keys() <= (prices.keys() & ranks.keys() & rows.keys()):
        return weights, policy
    today = date.fromisoformat(day)
    unlocked = [c for c in held if not plan.minimumHold or minimum_hold_ready(held[c], today, plan.minimumHold)]
    if not unlocked:
        return weights, policy
    old = max(unlocked, key=ranks.get)
    # Only challenge a retained seat with a better rank. Recompute the full allocation, e.g. risk parity.
    candidates = [c for c in plan.ranked if c != old and (c in held or ranks[c] < ranks[old])]
    alternative = plan.model_copy(update={"ranked": candidates})
    proposed, terms = cross_allocation.targets(alternative, book, prices, panel, day)
    if not proposed or held.keys() - proposed.keys() != {old} or len(proposed) != len(held):
        return weights, policy
    new, = proposed.keys() - held.keys()
    if new not in rows:
        return weights, policy
    prior, challenger = (rows[c].get("momentum_5") for c in (old, new))
    if not all(v is not None and isfinite(v) for v in (prior, challenger)):
        return weights, policy
    hurdle = rotation_cost(book, proposed, terms, prices, old, new)
    # Returns are realised five-day strength, not a forecast of the next five days.
    rotate = hurdle is not None and challenger > 0 and round(challenger - prior - hurdle, 12) > 0
    signals.append(dict(kind="ROTATE" if rotate else "KEEP", code=old, candidate=new,
                        rank=ranks[old], candidateRank=ranks[new], stock5=prior, candidate5=challenger,
                        hurdle=hurdle))
    return (proposed, terms) if rotate else (weights, policy)
