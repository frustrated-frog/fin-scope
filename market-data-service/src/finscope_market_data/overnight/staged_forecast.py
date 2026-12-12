"""Independent, date-balanced forecasts from information frozen before each decision.

All amounts are fractions of the original entry price. The second leg is an
increment, so adding the two predictions charges the round-trip cost only once.
"""
from datetime import datetime
import hashlib
import json
import logging
from statistics import fmean

import numpy as np

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import environment
from finscope_market_data.overnight.direction_blend import blend
from finscope_market_data.overnight.engine import TARGETS
from finscope_market_data.overnight.market_context import PROTOCOL
from finscope_market_data.overnight.v2_evidence import DIRECTION

logger = logging.getLogger(__name__)
VERSION = 'overnight-staged-v3'
# Penalties in units of complete trading days, independent of the daily stock count.
PRIOR_DAYS = 12
MAX_MOVE = .06


def verified_market(db, day, cutoff, decision):
    """Return the original market tape and valid quotes available at the requested instant."""
    record = db.execute('''SELECT received_at, payload FROM overnight_context_snapshot
        WHERE signal_date=? AND cutoff=? AND received_at<=?''', (day, cutoff, decision)).fetchone()
    if not record:
        return
    received, raw = record
    snapshot = json.loads(raw)
    market = snapshot.get('market') or {}
    if (snapshot.get('signalDate') != day or snapshot.get('cutoff') != cutoff
            or snapshot.get('receivedAt') != received or market.get('protocol') != PROTOCOL
            or market.get('quality') != 'SUFFICIENT'
            or not day + 'T00:00' <= market.get('observedAt', '') <= market.get('receivedAt', '') <= received <= decision):
        return
    quotes = {code: quote for code, quote in market['quotes'].items()
              if market['observedAt'] <= quote.get('observedAt', '') <= quote.get('receivedAt', '') <= market['receivedAt']
              and quote.get('observedAt', '') < decision and number(quote.get('return')) is not None}
    if len(quotes) < .8 * max(1000, market['expectedSymbols']):
        return
    return snapshot, quotes


def market_inputs(db, day, cutoff, rows):
    tape = verified_market(db, day, cutoff, f'{day}T{cutoff}:00')
    if not tape:
        return
    snapshot, quotes = tape
    received = snapshot['receivedAt']
    mean = fmean(q['return'] for q in quotes.values())
    breadth = fmean(q['return'] > 0 for q in quotes.values())
    for row in rows:
        quote = quotes.get(row['code'])
        if cutoff != '15:00' and quote and number(quote.get('drawdown')) is not None:
            if cutoff == '14:45':
                row['scanQuote'] = {'at': quote['observedAt'], 'return': quote['return'],
                                    'source': snapshot['market'].get('source'), 'price': quote.get('price'),
                                    'amount': quote.get('amount'), 'receivedAt': quote.get('receivedAt')}
            row['market'] = {'relative': quote['return'] - mean, 'drawdown': quote['drawdown'],
                             'breadth': breadth, 'receivedAt': received}

    try:
        environment.attach(snapshot, quotes, rows, mean, breadth)
    except (KeyError, ValueError, TypeError, AttributeError) as error:
        logger.exception('Invalid industry snapshot on %s %s', day, cutoff)
        for row in rows:
            row.pop('tape', None)
            row['environmentError'] = type(error).__name__


def enrich(db, panel):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_context_snapshot'").fetchone():
        return
    for (day, cutoff), rows in panel.items():
        market_inputs(db, day, cutoff, rows)


def inputs(row, target):
    """The same joint family supplies both anchors. No ex-post family selection."""
    forecasts = row['forecasts']
    opening = number(forecasts.get('OPEN', {}).get('JOINT'))
    end = number(forecasts.get(target, {}).get('JOINT'))
    continuation = end - opening if end is not None and opening is not None else None
    market = row.get('market', {})
    up = None if row.get('priorOnly') else row['up']
    values = (opening, continuation, up, row.get('downside'), market.get('relative'),
              market.get('drawdown'), market.get('breadth'))
    centers = (0, 0, .5, .2, 0, -.02, .5)
    scales = (.01, .01, .15, .2, .05, .03, .3)
    x = [0. if v is None else (v - c) / scale for v, c, scale in zip(values, centers, scales)]
    if target == 'OPEN':
        prior = opening or 0.
    else:
        prior = .5 * (continuation or 0.)
    return np.clip([1., *x], -2., 2.), float(prior)


def increments(groups, decision, target):
    """Never infer the opening label from a later exit or mix revised entry prices."""
    pairs = []
    for group in groups:
        paired = []
        for row, value, at in group:
            opening = row['labels'].get('OPEN')
            if not opening or datetime.fromisoformat(opening[0]) >= decision:
                continue
            prices = row.get('entryPrices', {})
            if not prices.get('OPEN') or prices['OPEN'] <= 0 or prices['OPEN'] != prices.get(target):
                continue
            paired.append((row, value - opening[1], max(at, opening[0])))
        if paired:
            pairs.append(paired)
    return pairs


def fit(groups, live, target, minimum_days):
    """Fit residuals around the frozen forecast, with bounded influence per date."""
    data = []
    sizes = []
    for group in groups:
        sizes.append(len(group))
        for row, y, at in group:
            x, prior = inputs(row, target)
            data.append((row['reportId'], x.tolist(), prior, y, at))
    info = {'days': len(groups), 'minimumDays': minimum_days, 'samples': len(data),
            'through': max((r[4] for r in data), default=None),
            'fingerprint': hashlib.sha256(json.dumps([VERSION, target, data, sizes], allow_nan=False).encode()).hexdigest()}
    if len(groups) < minimum_days:
        return info, None
    x = np.array([r[1] for r in data])
    residual = np.array([r[3] - r[2] for r in data])
    residual = np.clip(residual, -MAX_MOVE, MAX_MOVE)
    weights = np.repeat(1. / np.array(sizes), sizes)
    weighted = x.T * weights
    beta = np.linalg.solve(weighted @ x + PRIOR_DAYS * np.eye(x.shape[1]), weighted @ residual)
    info['coefficients'] = beta.tolist()
    estimates = []
    for row in live:
        vector, prior = inputs(row, target)
        prediction = float(prior + vector @ beta)
        estimates.append(prediction)
    return info, estimates


def predict(groups, decision, live, minimum_days, minimum_peers):
    info = blend(groups[DIRECTION], live, minimum_days)
    result = {'version': VERSION, 'direction': info, 'targets': {},
              'marketCount': sum('market' in row for row in live),
              'marketThrough': max((r['market']['receivedAt'] for r in live if 'market' in r), default=None)}
    if 'OPEN' not in groups or len(live) < 3:
        return result
    opening_info, opening = fit(groups['OPEN'], live, 'OPEN', minimum_days)
    for target in TARGETS:
        stats, change = opening_info, [0.] * len(live)
        if target != 'OPEN':
            eligible = [g for g in increments(groups[target], decision, target) if len(g) >= minimum_peers]
            stats, change = fit(eligible, live, target, minimum_days)
        result['targets'][target] = stats
        if opening is None or change is None:
            continue
        rows = [{'code': row['code'], 'reportId': row['reportId'], 'opening': gap,
                 'increment': move, 'expected': gap + move} for row, gap, move in zip(live, opening, change)]
        if len({r['expected'] for r in rows}) > 1:
            stats['rows'] = sorted(rows, key=lambda r: (-r['expected'], r['code']))
    return result
