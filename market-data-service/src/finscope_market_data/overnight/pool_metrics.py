"""Identical complete-list comparisons across the tail probability experiments."""
from statistics import fmean

from finscope_market_data.overnight import pool_risk


def settle(window, lists=None):
    if lists is None:
        lists = window['risk']['lists']
    actual = {r['code']: r['return'] for r in window['rows'] if 'return' in r}
    required = set().union(*lists.values())
    if not required.issubset(actual):
        return None
    outcome = {c: pool_risk.classify(actual[c]) for c in required}
    base = set(lists['base'])
    result = {}
    for arm, codes in lists.items():
        added, removed = set(codes) - base, base - set(codes)
        result[arm] = {'mean': fmean(actual[c] for c in codes), 'changed': len(added),
                       'up': sum(outcome[c] == 1 for c in codes), 'down': sum(outcome[c] == -1 for c in codes),
                       'lostUp': sum(outcome[c] == 1 for c in removed),
                       'avoidedDown': sum(outcome[c] == -1 for c in removed),
                       'addedUp': sum(outcome[c] == 1 for c in added),
                       'addedDown': sum(outcome[c] == -1 for c in added)}
    return result


def summarize_arm(paired, key):
    if not paired:
        return {}
    values = [p[key] for p in paired]
    result = {k: fmean(r[k] for r in values) if k == 'mean' else sum(r[k] for r in values) for k in values[0]}
    differences = sorted(p[key]['mean'] - p['base']['mean'] for p in paired)
    result['withoutBest'] = fmean(differences[:-1]) if len(differences) > 1 else None
    return result
