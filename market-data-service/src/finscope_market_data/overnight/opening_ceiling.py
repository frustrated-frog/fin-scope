"""One-sided check for a first bar closing exactly at an inferred daily price ceiling."""
from math import isclose, isfinite
import re

from finscope_market_data.overnight.scanner import SECURITY_FLAG

VERSION = 'opening-ceiling-blend-v1'
FIELD = 'ceilingBlendProbability'


def cents(price):
    if type(price) not in (float, int) or not isfinite(price) or price <= 0:
        return None
    value = price * 100
    if not isfinite(value) or not isclose(value, round(value), abs_tol=1.e-7, rel_tol=0.):
        return None
    return round(value)


def band(code, previous):
    # Only boards covered by the original scanner. Infer both ends in integer cents, half up.
    price = cents(previous)
    if not price:
        return None
    if re.fullmatch(r'(?:300|301)\d{3}\.SZ', code):
        percent = 20
    elif re.fullmatch(r'(?:(?:600|601|603|605)\d{3}\.SH|(?:000|001|002|003)\d{3}\.SZ)', code):
        percent = 10
    else:
        return None
    return [min(price - 1, (price * (100 - percent) + 50) // 100),
            max(price + 1, (price * (100 + percent) + 50) // 100)]


def freeze(groups, activity, gap):
    # An activity reference requires at least five valid prior openings in ten sessions.
    # Use the same prior session as the gap model, never an ex-date check received afterwards.
    if not gap or not activity:
        return None
    excluded, refs = set(), {}
    for group in groups.values():
        for row in group['rows']:
            code = row['code']
            name = ''.join((row.get('name') or '').upper().split())
            if not name or SECURITY_FLAG.search(name) or name.startswith(('XD', 'XR', 'DR')):
                excluded.add(code)
            if code not in activity['references'] or code not in gap['references']:
                continue
            limits = band(code, gap['references'][code][1])
            if limits:
                refs[code] = limits
    refs = {c: bounds for c, bounds in refs.items() if c not in excluded}
    if not refs:
        return None
    return {'version': VERSION, 'referenceId': gap['referenceId'], 'session': gap['session'], 'references': refs}


def at_ceiling(limits, bar):
    if not limits or bar.amount <= 0 or bar.high <= bar.low:
        return False
    low, high = limits
    prices = [cents(v) for v in (bar.open, bar.low, bar.high, bar.close)]
    return (all(v is not None and low <= v <= high for v in prices)
            and prices[2] == prices[3] == high)


def predict(limits, bar, blend):
    # A reference inferred from raw prices may be wrong, e.g. after a corporate action.
    # Give equal weight to the unrestricted forecast and the zero headroom scenario.
    return blend / 2 if at_ceiling(limits, bar) else blend
