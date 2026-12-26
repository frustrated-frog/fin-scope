"""Research-only market adjustment for tail predictions. Never reads a next-session result."""
from statistics import fmean, median, pstdev

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import morning_pool
from finscope_market_data.overnight.scanner import SCANNABLE_CODE
from finscope_market_data.overnight.tail_selection import CUTOFFS, MIN_PEERS

VERSION = 'overnight-morning-market-shift-v1'
HISTORY = 5
MIN_QUOTES = 20
MAX_CALL_DIFFERENCE = 18


def breadth(records):
    """Share of advancing liquid stocks in the previous daily package, including flats in the denominator."""
    changes = {}
    for row in records:
        code, market = row.symbol.code, row.symbol.market.value
        name = row.name.strip().upper()
        if (market not in ('SH', 'SZ') or not SCANNABLE_CODE.fullmatch(code) or not row.is_a_share
                or not name or 'ST' in name or '退' in name
                or min(row.open, row.close, row.previous_close, row.volume) <= 0):
            continue
        if (market, code) in changes:
            raise ValueError('Duplicate stock in the previous daily package')
        changes[market, code] = row.close > row.previous_close
    return fmean(changes.values()) if len(changes) >= MIN_QUOTES else None


def turnover(observations):
    """All observed quotes in the price scan before selecting candidates, one per code."""
    values = {}
    for row in observations:
        code, amount = row['instrumentCode'], row['amount']
        if not code or code in values or number(amount) is None or amount < 0:
            raise ValueError('Invalid or repeated price scan observation')
        values[code] = amount
    active = [v for v in values.values() if v > 0]
    return median(active) if len(active) >= MIN_QUOTES else None


def activity(history, current):
    """Use exactly five preceding exchange sessions at the same scan time. No skipping a gap."""
    if len(history) != HISTORY or current is None or None in history:
        return None
    if any(number(v) is None or v <= 0 for v in [*history, current]):
        raise ValueError('Invalid scan turnover')
    return fmean(.5 if v == current else float(v < current) for v in history)


def _adjust(values, market, relative):
    if any(number(v) is None or not 0 <= v <= 1 for v in (market, relative)):
        raise ValueError('Invalid market fraction')
    pooled = morning_pool.probabilities(values)
    if len(values) < MIN_PEERS or max(values) == min(values):
        return pooled
    delta = pstdev(values) * ((market + relative) / 2 - .5)
    return [min(1., max(0., p + delta)) for p in pooled]


def decide(issued, market, activity_by_cut, difference):
    """The running count includes every previous issue, even unpriced names. Only the last issue counts."""
    if type(difference) is not int or abs(difference) > MAX_CALL_DIFFERENCE:
        raise ValueError('Invalid cumulative call difference')
    groups = {cut: {} for cut in CUTOFFS}
    for row in issued:
        cut, code, p = row['cutoff'], row['code'], row['base']
        if (cut not in groups or not code or code in groups[cut]
                or number(p) is None or not 0 <= p <= 1):
            raise ValueError('Invalid or duplicate market forecast')
        groups[cut][code] = p
    original = {c: p for group in groups.values() for c, p in group.items()}
    if market is None or any(group and activity_by_cut.get(cut) is None for cut, group in groups.items()):
        return original, difference, 'MISSING_CONTEXT'
    candidate = {}
    for cut, group in groups.items():
        if group:
            scores = _adjust(list(group.values()), market, activity_by_cut[cut])
            candidate.update(zip(group, scores, strict=True))
    change = sum(p > .5 for p in candidate.values()) - sum(p > .5 for p in original.values())
    if abs(difference + change) > MAX_CALL_DIFFERENCE:
        return original, difference, 'COUNT_LIMIT'
    return candidate, difference + change, 'APPLIED'
