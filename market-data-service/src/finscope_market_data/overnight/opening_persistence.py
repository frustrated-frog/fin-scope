"""A stock's prior 09:35–10:00 direction in two non-overlapping windows."""
from collections import defaultdict
from math import sqrt

from finscope_market_data.overnight import opening_update
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'opening-stock-persistence-v1'
OLDER = 60
RECENT = 20
TOTAL = OLDER + RECENT
# A one-standard-deviation excess in each window adds 0.05 log odds.
SLOPE = .05


def fit(history, day, cohort_id):
    start = opening_update.history_start(day)
    by_code = defaultdict(dict)
    for session, code, _, move in history:
        if not start <= session < day:
            continue
        if session in by_code[code]:
            raise ValueError('Duplicate stock persistence sample')
        by_code[code][session] = move > 0
    references = {}
    for code, moves in by_code.items():
        if len(moves) < TOTAL:
            continue
        rows = sorted(moves.items())[-TOTAL:]
        references[code] = {'start': rows[0][0], 'recentStart': rows[OLDER][0], 'through': rows[-1][0],
                            'olderUps': sum(up for _, up in rows[:OLDER]),
                            'recentUps': sum(up for _, up in rows[OLDER:]), 'sampleId': digest(rows)}
    return {'version': VERSION, 'cohortId': cohort_id, 'trainingId': digest(references), 'references': references}


def valid(model, day, cohort_id, codes):
    if not isinstance(model, dict):
        return False
    refs = model.get('references')
    if (model.get('version') != VERSION or model.get('cohortId') != cohort_id or not isinstance(refs, dict)
            or model.get('trainingId') != digest(refs) or not refs.keys() <= set(codes)):
        return False
    start = opening_update.history_start(day)
    for ref in refs.values():
        if not isinstance(ref, dict) or not all(isinstance(ref.get(k), str)
                                                for k in ('start', 'recentStart', 'through', 'sampleId')):
            return False
        if not start <= ref['start'] < ref['recentStart'] < ref['through'] < day:
            return False
        for key, size in (('olderUps', OLDER), ('recentUps', RECENT)):
            if type(ref.get(key)) is not int or not 0 <= ref[key] <= size:
                return False
    return True


def adjustment(model, code):
    ref = model['references'].get(code)
    if ref is None:
        return 0.
    # Standardize each excess under even odds. A tie or a weak window vetoes the adjustment.
    older = (2 * ref['olderUps'] - OLDER) / sqrt(OLDER)
    recent = (2 * ref['recentUps'] - RECENT) / sqrt(RECENT)
    if min(older, recent) <= 0:
        return 0.
    return SLOPE * (older + recent) / 2
