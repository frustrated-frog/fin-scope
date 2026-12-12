"""Resolve dated industry snapshots against the exchange-qualified overnight quote keys."""
from functools import lru_cache
from statistics import fmean

from finscope_market_data.forecast.industry_features import IndustryMembership


def stock_key(code):
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return code
    if code.startswith('6'):
        return code + '.SH'
    if code.startswith(('0', '3')):
        return code + '.SZ'
    if code.startswith(('4', '8', '92')):
        return code + '.BJ'
    # Keep unrecognized members in the coverage denominator.
    return code


@lru_cache(maxsize=512)
def normalized(codes):
    return frozenset(stock_key(code) for code in codes)


def active_industries(snapshot, fallback=()):
    """Do not replace a frozen list (including an empty list) with a later directory."""
    records = fallback
    if 'memberships' in snapshot:
        records = [IndustryMembership(item['industry'], item['available_on'], tuple(item['codes']))
                   for item in snapshot['memberships']]
    active = {}
    for record in sorted(records, key=lambda r: r.available_on):
        if record.industry.startswith('881') and record.available_on <= snapshot['signalDate']:
            active[record.industry] = normalized(tuple(record.codes))
    return active


def sector_members(code, active):
    names = sorted(name for name, members in active.items() if code in members)
    peers = set().union(*(active[name] for name in names))
    peers.discard(code)
    return names, peers


def industry_stats(code, active, quotes):
    names, members = sector_members(code, active)
    peers = sorted(members.intersection(quotes))
    if code not in quotes or len(peers) < 5 or len(peers) < .75 * len(members):
        return None
    returns = [quotes[c]['return'] for c in peers]
    mean = fmean(returns)
    return {'industries': names, 'peers': len(peers), 'universe': len(members),
            'mean': mean, 'breadth': fmean(value > 0 for value in returns),
            'relative': quotes[code]['return'] - mean}
