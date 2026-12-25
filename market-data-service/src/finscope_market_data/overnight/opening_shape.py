"""Rank first bars against the same stock's recent activity, without changing direction probabilities."""
from collections import defaultdict
from math import expm1, isfinite, log

import numpy as np

from finscope_market_data.overnight import continuation, opening_ceiling, opening_resolution, opening_update
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'opening-shape-rank-v1'
SCORE = 'shapeScore'
RANKS = ((SCORE, 'shapeRank'), ('typicalProbability', 'shapeTypicalRank'),
         ('cohortProbability', 'shapeCohortRank'))


def reference(activity, typical):
    prior_amount, median_move = typical
    return [prior_amount, median_move / activity[1]]


def features(x, ref):
    # Positions within the first bar are centered on zero. The shorter wick is zero
    # whenever the opening or ending print lies at either extreme.
    move, _, width, position, amount = x[:5]
    opening_position = position - move / width
    wick = max(0., .5 - max(abs(position), abs(opening_position)))
    return [wick, log(expm1(amount) / ref[0]), ref[1]]


def fit(sample, activity, typical, names, day, cohort):
    if cohort['days'] != opening_update.CALIBRATION_DAYS or cohort['through'] >= day:
        return None
    data = [(d, c, features(x, reference(activity[d, c], typical[d, c])))
            for d, c, x, _ in sample if cohort['start'] <= d <= cohort['through']
            and (d, c) in activity and (d, c) in typical]
    refs = {c: reference(activity[day, c], typical[day, c]) for c in names
            if (day, c) in activity and (day, c) in typical}
    if len({r[0] for r in data}) < cohort['days'] // 2 or len(refs) < MIN_PEERS:
        return None
    dates, _, x = map(np.asarray, zip(*data))
    weights = continuation.weights(dates)
    center = np.average(x, axis=0, weights=weights)
    spread = np.sqrt(np.average((x - center) ** 2, axis=0, weights=weights))
    if np.any(spread < 1.e-8):
        return None
    model = {'version': VERSION, 'cohortId': cohort['trainingId'], 'trainingId': digest(data),
             'center': center.tolist(), 'spread': spread.tolist(),
             'references': refs, 'referenceId': digest(refs)}
    prior = [r for r in sample if cohort['start'] <= r[0] <= cohort['through']]
    resolution = opening_resolution.fit(prior, cohort, model, data)
    if resolution:
        model['resolution'] = resolution
    return model


def valid(model, activity, names):
    if not isinstance(model, dict) or not isinstance(activity.get('typical'), dict):
        return False
    values = activity.get('references')
    typical = activity['typical'].get('references')
    if not isinstance(values, dict) or not isinstance(typical, dict):
        return False
    try:
        refs = {c: reference(values[c], typical[c]) for c in names if c in values and c in typical}
        if not all(all(isfinite(x) for x in pair) and pair[0] > 0 for pair in refs.values()):
            return False
    except (TypeError, ValueError, KeyError, IndexError, ZeroDivisionError, OverflowError):
        return False
    for key in ('center', 'spread'):
        vector = model.get(key)
        if (not isinstance(vector, list) or len(vector) != 3
                or not all(type(x) in (float, int) and isfinite(x) for x in vector)):
            return False
    return (model.get('version') == VERSION and model.get('cohortId') == activity['cohortId']
            and min(model['spread']) >= 1.e-8 and len(refs) >= MIN_PEERS
            and model.get('references') == refs and model.get('referenceId') == digest(refs))


def score(model, code, bar, limits=None):
    ref = model['references'].get(code)
    if ref is None:
        return None
    if opening_ceiling.at_ceiling(limits, bar):
        return -4.
    x = np.asarray(features(opening_update.features(bar), ref))
    wick, amount, trend = continuation.scale(x, model)
    return float((wick - amount + trend) / 3)


def rank(rows):
    """Fix all three lists from the same available scores, before filtering any labels."""
    for row in rows:
        for _, key in RANKS:
            row.pop(key, None)
    paired = [r for r in rows if all(field in r for field, _ in RANKS)]
    if len(paired) < MIN_PEERS:
        return
    quota = len(paired) // 4
    lists = []
    for field, key in RANKS:
        ordered = sorted(paired, key=lambda r: -r[field])
        if ordered[quota - 1][field] == ordered[quota][field]:
            return
        lists.append((key, ordered[:quota]))
    for key, selected in lists:
        for i, row in enumerate(selected, 1):
            row[key] = i


def compare(windows):
    batches = [w['rows'] for w in windows if any('shapeRank' in r for r in w['rows'])]
    if not batches:
        return None

    def counts(key):
        chosen = [r for rows in batches for r in rows if key in r]
        settled = [r for r in chosen if r['status'] == 'SETTLED']
        return {'selected': len(chosen), 'settled': len(settled),
                'up': sum(r['actualMove'] > 0 for r in settled),
                'verified': sum(r['verified'] for r in settled),
                'verifiedUp': sum(r['verified'] and r['actualMove'] > 0 for r in settled)}

    return {'version': VERSION, 'days': len(batches), 'shape': counts('shapeRank'),
            'typical': counts('shapeTypicalRank'), 'cohort': counts('shapeCohortRank'),
            'quotes': sum('probability' in r for rows in batches for r in rows),
            'paired': sum(all(field in r for field, _ in RANKS) for rows in batches for r in rows)}


def by_stock(windows):
    """Re-rank the union, including pending quotes. A missing outcome must not free a slot."""
    batches = defaultdict(lambda: defaultdict(list))
    for window in windows:
        if not window.get('rankingClosed'):
            continue
        for row in window['rows']:
            if 'probability' in row:
                batches[window['day'], window['costBps']][row['code']].append(row)
    results = []
    for cost in sorted({fee for _, fee in batches}):
        pooled = []
        conflicts, duplicates = 0, 0
        for (day, fee), stocks in batches.items():
            if fee != cost or not any(SCORE in r for copies in stocks.values() for r in copies):
                continue
            rows = []
            for copies in stocks.values():
                row = copies[0].copy()
                keys = ('close', *(field for field, _ in RANKS))
                if any(any(r.get(k) != row.get(k) for k in keys) for r in copies[1:]):
                    conflicts += 1
                    continue
                duplicates += len(copies) - 1
                outcomes = {(r['actualMove'], r['verified']) for r in copies if r['status'] == 'SETTLED'}
                if len(outcomes) > 1:
                    conflicts += 1
                    row['status'] = 'CONFLICT'
                elif outcomes:
                    move, verified = outcomes.pop()
                    row.update(status='SETTLED', actualMove=move, verified=verified)
                rows.append(row)
            rank(rows)
            pooled.append({'day': day, 'rows': rows})
        comparison = compare(pooled)
        if comparison:
            results.append({'costBps': cost, 'duplicates': duplicates, 'conflicts': conflicts,
                            'comparison': comparison})
    return results
