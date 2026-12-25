"""Compare rankings with the original 09:35 call count, including unsettled quotes."""
from collections import Counter
from math import isfinite

VERSION = 'opening-fixed-quota-v1'


def reserve(rows, base, trial):
    """Choose both sets without consulting outcomes. A boundary tie voids the whole comparison."""
    if any(r.get(k) is None for r in rows for k in (base, trial)):
        return 'incomplete'
    if any(type(r[k]) not in (int, float) or not 0 <= r[k] <= 1 for r in rows for k in (base, trial)):
        raise ValueError('Invalid opening probability')
    original = {r['code'] for r in rows if r[base] > .5}
    size = len(original)
    ordered = sorted(rows, key=lambda r: -r[trial])
    if 0 < size < len(rows) and ordered[size - 1][trial] == ordered[size][trial]:
        return 'tied'
    return original, {r['code'] for r in ordered[:size]}


def compare(batches, *, base, trial, target):
    """Reserve per independent list. Missing outcomes shared by both lists cancel in the bounds."""
    totals = Counter()
    gains = Counter()
    seen = set()
    for day, rows in batches:
        if not rows:
            continue
        keys = {(day, r['code']) for r in rows}
        if len(keys) != len(rows) or not seen.isdisjoint(keys):
            raise ValueError('Duplicate opening quote at fixed quota')
        seen.update(keys)
        chosen = reserve(rows, base, trial)
        if isinstance(chosen, str):
            totals[chosen] += 1
            continue
        before, after = chosen
        values = {r['code']: r.get(target) for r in rows}
        if any(type(v) not in (int, float) or not isfinite(v) or v <= -1 for v in values.values() if v is not None):
            raise ValueError('Invalid opening return')
        up = {c for c, v in values.items() if v is not None and v > 0}
        missing = {c for c, v in values.items() if v is None}
        totals.update(quotes=len(rows), slots=len(before), replaced=len(before - after),
                      baseUp=len(before & up), trialUp=len(after & up),
                      baseMissing=len(before & missing), trialMissing=len(after & missing),
                      removedMissing=len((before - after) & missing), addedMissing=len((after - before) & missing))
        gains[day] += len(after & up) - len(before & up)
    gain = sum(gains.values())
    counts = ('quotes', 'slots', 'replaced', 'baseUp', 'trialUp', 'baseMissing', 'trialMissing',
              'removedMissing', 'addedMissing', 'incomplete', 'tied')
    return {'version': VERSION, **{k: totals[k] for k in counts}, 'days': len(gains),
            'confirmedGain': gain, 'gainWithoutBest': gain - max(gains.values()) if len(gains) > 1 else None,
            'minGain': gain - totals['removedMissing'], 'maxGain': gain + totals['addedMissing']}
