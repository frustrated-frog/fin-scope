"""Independent price marks for after-close comparisons. Never infer a quote from a fill or a later cache."""
from collections import Counter
import logging
import sqlite3

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import morning_postclose as study
from finscope_market_data.overnight import morning_price_marks as marks, opening_marks

logger = logging.getLogger(__name__)
ARMS = ('base', 'pooled', 'ranked')


def key(day, code):
    return f'postclose-morning-price|{day}|{code}'


def cohorts(db, database, now):
    """Only a registration already on disk before the auction can join the regular settlement queue."""
    signal = previous_session(now.date())
    if not signal:
        return {}
    try:
        if not study.location(database, signal).is_file() or study.window(signal)[1].date() != now.date():
            return {}
        value = study.load(db, database, signal, now, verify_inputs=False)
        groups = {}
        for row in value['rows']:
            entry = groups.setdefault(row['cutoff'], dict(fingerprint=value['fingerprint'], rows=[]))
            entry['rows'].append(row)
        return groups
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError, OSError, sqlite3.Error):
        logger.warning('Invalid post-close comparison for %s', signal, exc_info=True)
        return {}


def _score(rows, verified):
    sample = [r for r in rows if r['status'] == 'PRICED' and (not verified or r['verified'])]
    if not sample:
        return None
    stats = opening_marks.direction_scores(sample, ARMS)
    # Ranking redistributes scores at fixed quota. It is not an estimate of calibrated probability.
    stats['ranked'].pop('brier')
    for arm in ARMS[1:]:
        changed = [r for r in sample if (r[arm] > .5) != (r['base'] > .5)]
        corrected = sum((r[arm] > .5) == r['up'] for r in changed)
        unknown = sum((r[arm] > .5) != (r['base'] > .5) for r in rows) - len(changed)
        gain = stats[arm]['correct'] - stats['base']['correct']
        stats[arm].update(corrected=corrected, worsened=len(changed) - corrected, unknown=unknown,
                          gain=gain, worst=gain - unknown)
    return stats


def review(db, database, signal, through):
    """Recreate the original inputs before reading marks. Keep all unavailable forecasts in the denominator."""
    value = study.load(db, database, signal, through)
    target = value['targetDate']
    start, end = opening_marks.bounds(target)
    state = 'NOT_DUE' if through <= start else 'COLLECTING' if through < end else 'CLOSED'
    actions = db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_action_verification'").fetchone()
    rows = []
    for row in value['rows']:
        price = dict(status='NOT_DUE')
        if through > start:
            price = marks.read_mark(db, target, row['code'], row['cutoff'], value['fingerprint'],
                                    through, actions, price_key=key)
            if price['status'] == 'NO_MARK' and through < end:
                price['status'] = 'COLLECTING'
        rows.append({**row, **price})
    return dict(forecastId=value['fingerprint'], origin=value['origin'], eligible=False,
                sealedAt=value['sealedAt'], reviewedAt=through.isoformat(), state=state,
                signalDate=str(signal), targetDate=target, costBps=value['costBps'], windows=value['windows'],
                forecasts=len(rows), counts=dict(Counter(r['status'] for r in rows)), rows=rows,
                scores=_score(rows, False), verifiedScores=_score(rows, True))
