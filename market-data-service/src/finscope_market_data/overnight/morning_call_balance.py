"""Research-only direction scores after both tail windows. Never replace the original probabilities."""
from statistics import pstdev

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import morning_pool
from finscope_market_data.overnight.morning_market_shift import MAX_CALL_DIFFERENCE
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'overnight-morning-call-balance-v1'


def decide(original, difference):
    """Use only the latest issue per stock and the preceding cumulative change in up calls."""
    if type(difference) is not int or abs(difference) > MAX_CALL_DIFFERENCE:
        raise ValueError('Invalid cumulative morning call count')
    if any(not isinstance(c, str) or not c or number(p) is None or not 0 <= p <= 1
           for c, p in original.items()):
        raise ValueError('Invalid merged morning forecast')
    values = list(original.values())
    if len(values) < MIN_PEERS or min(values) == max(values):
        return original.copy(), difference, 'NO_SPREAD'

    # The existing shrinkage leaves a third of the cross-sectional deviation. At the count
    # limit, move one such deviation against the accumulated excess. Preserve neutral issues.
    adjustment = pstdev(values) * difference / (3 * MAX_CALL_DIFFERENCE)
    scores = {code: .5 if original[code] == .5 else min(1., max(0., score - adjustment))
              for code, score in zip(original, morning_pool.probabilities(values), strict=True)}
    change = sum(p > .5 for p in scores.values()) - sum(p > .5 for p in values)
    if abs(difference + change) > MAX_CALL_DIFFERENCE:
        return original.copy(), difference, 'COUNT_LIMIT'
    return scores, difference + change, 'APPLIED'
