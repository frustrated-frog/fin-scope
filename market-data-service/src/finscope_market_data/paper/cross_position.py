"""Research-only profit protection and entry sizing on a frozen parent portfolio."""
from math import isfinite

from . import cross_targets
from .engine import one_lot_cost, trading_lot


class StagedProfit:
    """One tranche per closing peak. Only actual next-open sales consume the tranche."""

    def __init__(self):
        self.remaining = {}

    def reset(self, code):
        self.remaining.pop(code, None)

    @staticmethod
    def record_close(book, events, day):
        # Read the settled position rather than subtracting a sale from yesterday's
        # shares. New entitlement shares may have been booked before the open.
        for signal in events:
            if signal["kind"] in ("TRIM", "PROTECT"):
                position = book["positions"].get(signal["code"], {})
                signal.update(heldAfter=sum(q for _, q in position.get("lots", [])), heldDay=day)

    def apply(self, weights, policy, book, events):
        held = book["positions"]
        for code in list(self.remaining):
            if code not in held:
                self.reset(code)
        # A parent exit or another full liquidation supersedes any staged sale.
        events[:] = [s for s in events if s["kind"] != "DEFER" or weights is None or s["code"] in weights]
        if not weights or not policy or not policy.get("method"):
            return
        for signal in events:
            code = signal["code"]
            if signal["kind"] != "DEFER" or code not in weights:
                continue
            quantity = sum(n for _, n in held[code]["lots"])
            lot = trading_lot(code)
            # Round the sale down. A single lot stays intact until the final exit.
            amount = self.remaining.setdefault(code, quantity // (2 * lot) * lot)
            signal.update(kind="TRIM" if amount else "PROTECT", beforeShares=quantity, trimShares=amount)
        if weights.keys() & self.remaining.keys():
            # The matcher decrements this very ledger on fills, including partial fills and retries.
            policy["profitReductions"] = self.remaining


def tilt_entries(plan, weights, policy, book, raw, signals):
    """Transfer at most five points between new seats, never sell a holding to fund it."""
    if (not plan or not weights or plan.expectedReturns or plan.exposurePolicy or book.get("stale")
            or not policy or not policy.get("method") or book["equity"] <= 0):
        return weights
    ranks = {c: i for i, c in enumerate(plan.ranked, 1) if c in weights and c not in book["positions"]}
    if len(ranks) < 2:
        return weights
    best, last = min(ranks, key=ranks.get), max(ranks, key=ranks.get)
    prices = {c: raw[c].close for c in weights.keys() | book["positions"].keys()
              if c in raw and raw[c].close and isfinite(raw[c].close) and raw[c].close > 0}
    if (weights.keys() | book["positions"].keys()) - prices.keys():
        return weights
    cap = min(.40, plan.maxWeight)
    minimum = one_lot_cost(last, prices[last]) / book["equity"]
    shift = min(.05, cap - weights[best], weights[last] - minimum)

    def skip(reason):
        signals.append(dict(kind="SIZE_WAIT", code=best, rank=ranks[best], original=weights[best], reason=reason))
        return weights

    if shift < 1e-10:
        return skip("CAP" if cap <= weights[best] else "BUDGET")
    proposed = dict(weights)
    proposed[best] += shift
    proposed[last] -= shift
    # Check for rounding side-effects at the close. The actual opening budget
    # and lot sizes will be recomputed from the auction, without a future quote.
    preview = dict(book, crossAllocation=policy, crossReduceOnly=[])
    _, before = cross_targets.allocations(preview, weights, prices)
    _, after = cross_targets.allocations(preview, proposed, prices)
    if any(not after.get(c) or (c not in (best, last) and before[c] != after[c]) for c in weights):
        return skip("SEATS")
    if after[best] <= before[best]:
        return skip("LOT")
    if after[best] * prices[best] > cap * book["equity"] + 1e-8:
        return skip("CAP")
    for code in (best, last):
        signals.append(dict(kind="SIZE", code=code, rank=ranks[code], original=weights[code],
                            weight=proposed[code], estimated=after[code], originalShares=before[code]))
    policy["entryCap"] = (best, cap)
    return proposed
