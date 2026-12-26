"""Shadow correction for stocks that frequently finish 09:35–10:00 unchanged."""
from math import isfinite

from finscope_market_data.overnight import opening_activity, opening_ceiling, opening_flat
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'opening-flat-history-v1'
FIELD = 'flatHistoryProbability'
LOOKBACK = 20
MIN_OBSERVATIONS = LOOKBACK // 2


def sessions(day):
    return opening_activity.previous_dates(day, LOOKBACK)


def freeze(day, codes, observations, cohort_id):
    """One flag per previous exchange session. Never replace a missing session with an older one."""
    dates = sessions(day)
    refs = flags_on(dates, codes, observations)
    return {'version': VERSION, 'cohortId': cohort_id, 'sessions': list(dates),
            'references': refs, 'referenceId': digest(refs)}


def flags_on(dates, codes, observations):
    allowed = set(dates)
    by_code = {code: {} for code in codes}
    for session, code, move in observations:
        if code not in by_code or session not in allowed or move is None:
            continue
        if session in by_code[code] or not isfinite(move) or move <= -1:
            raise ValueError('Invalid or duplicate prior opening return')
        by_code[code][session] = 'F' if move == 0 else 'M'
    return {code: ''.join(values.get(d, '-') for d in dates) for code, values in by_code.items()}


def valid(model, day, codes, cohort_id):
    if not isinstance(model, dict):
        return False
    refs = model.get('references')
    dates = sessions(day)
    return (model.get('version') == VERSION and model.get('cohortId') == cohort_id
            and model.get('sessions') == list(dates) and isinstance(refs, dict) and refs.keys() == set(codes)
            and all(isinstance(s, str) and len(s) == len(dates) and set(s) <= set('FM-') for s in refs.values())
            and model.get('referenceId') == digest(refs))


def evaluate(flags, bar, limits, prior, previous):
    """A missing input leaves the preceding forecast in the paired denominator."""
    flat = flags.count('F')
    n = flat + flags.count('M')
    reason = None
    if prior is None:
        reason = 'NO_CALIBRATION'
    elif n < MIN_OBSERVATIONS:
        reason = 'SHORT_HISTORY'
    elif opening_flat.price_mass(bar) is None:
        reason = 'OFF_GRID'
    elif opening_ceiling.at_ceiling(limits, bar):
        reason = 'CEILING'
    probability = previous
    if not reason:
        rate = flat / n
        # In n draws with replacement from this history, how often would any tie recur?
        # Downweight isolated ties and apply only half the excess over the pooled prior.
        repeat = 1 - (1 - rate) ** n
        probability *= 1 - .5 * repeat * max(0., rate - prior)
    result = {FIELD: probability, 'flatHistorySamples': n, 'flatHistoryFlats': flat,
              'flatHistoryFallback': reason is not None}
    if reason:
        result['flatHistoryReason'] = reason
    return result
