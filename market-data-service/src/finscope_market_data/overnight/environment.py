"""Point-in-time market breadth, industry participation and acquisition-lane challengers."""
from collections import defaultdict
from datetime import datetime
import hashlib
import json
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.continuation_evidence import reorder
from finscope_market_data.overnight.industry_peers import active_industries, industry_stats
from finscope_market_data.overnight.v2_evidence import DIRECTION, FAMILIES

VERSION = 'overnight-environment-v1'
TARGET = '10:00'
PRIOR_DAYS = 12
LANES = ('MOMENTUM', 'PRICE_STRENGTH', 'BROAD_RESEARCH')


def regime_for(breadth):
    return 'BROAD_UP' if breadth >= .6 else 'BROAD_DOWN' if breadth <= .4 else 'MIXED'


def attach(snapshot, quotes, rows, mean, breadth):
    """All candidates share the same pre-decision tape. Peer readings always exclude the stock."""
    active = active_industries(snapshot)
    regime = regime_for(breadth)
    market = {'regime': regime, 'breadth': breadth, 'mean': mean, 'quotes': len(quotes),
              'receivedAt': snapshot['receivedAt'], 'fingerprint': snapshot.get('fingerprint')}
    family = max(FAMILIES, key=lambda f: sum(f in r.get('forecasts', {}).get(TARGET, {}) for r in rows))
    for row in rows:
        row['tape'] = market
        row['baseNet'] = number(row.get('forecasts', {}).get(TARGET, {}).get(family))
        sector = industry_stats(row['code'], active, quotes)
        row['industry'] = sector
        if not sector:
            continue
        if sector['mean'] > mean and sector['breadth'] > breadth:
            sector['tone'] = 'LEADING'
        elif sector['mean'] < mean and sector['breadth'] < breadth:
            sector['tone'] = 'LAGGING'
        else:
            sector['tone'] = 'DIVERGENT'


def key(row, field):
    if field == 'industry':
        return (row.get('industry') or {}).get('tone')
    if field == 'lane':
        return row.get('lane') if row.get('lane') in LANES else None
    return (row.get('tape') or {}).get('regime')


def correction(evidence, name):
    # One vote per day. Sparse effects shrink toward the original forecast.
    values = evidence.get(name, ())
    return sum(values) / (len(values) + PRIOR_DAYS)


def estimate(groups, direction, minimum):
    market, sector, lanes = defaultdict(list), defaultdict(list), defaultdict(list)
    audit = []
    for group in groups:
        observations = []
        for row, y, at in group:
            baseline = row['up'] if direction else row.get('baseNet')
            if baseline is None or not row.get('tape'):
                continue
            error = y - baseline
            if not direction:
                error = min(.06, max(-.06, error))
            observations.append((row, error, at))
        if len(observations) < minimum:
            continue
        audit.append([(r['reportId'], key(r, 'market'), key(r, 'industry'), key(r, 'lane'), err, at,
                       r['tape']['fingerprint']) for r, err, at in observations])
        market[key(observations[0][0], 'market')].append(fmean(err for _, err, _ in observations))
        for field, effects in (('industry', sector), ('lane', lanes)):
            buckets = defaultdict(list)
            for row, error, _ in observations:
                name = key(row, field)
                if name:
                    buckets[name].append(error)
            if len(buckets) < 2:
                continue
            # Distinguish a good candidate source from a good day. Require contemporaneous alternatives.
            overall = fmean(v for bucket in buckets.values() for v in bucket)
            for name, values in buckets.items():
                effects[name].append(fmean(values) - overall)
    digest = hashlib.sha256(json.dumps(audit, allow_nan=False).encode()).hexdigest()
    info = {'days': len(audit), 'samples': sum(map(len, audit)), 'fingerprint': digest,
            'through': max((item[5] for day in audit for item in day), default=None)}
    for name, effects in (('market', market), ('industry', sector), ('lane', lanes)):
        info[name] = {k: {'days': len(v), 'delta': correction(effects, k)} for k, v in effects.items()}
    return info


def delta(fit, field, row):
    return fit.get(field, {}).get(key(row, field), {}).get('delta', 0.)


def bounded(p):
    return min(1., max(0., p))


def predict(training, decision, live, cost, minimum_days, minimum_peers):
    holding = decision.strftime('%H:%M') == '15:00'
    minimum = 1 if holding else minimum_peers
    if len(live) < minimum or not all(r.get('tape') for r in live):
        return None
    fit = estimate(training[DIRECTION], True, minimum)
    rank = {} if holding else estimate(training[TARGET], False, minimum)
    if fit['days'] < minimum_days or (not holding and rank['days'] < minimum_days):
        return None
    rows = []
    for r in live:
        p = r['up']
        market = bounded(p + delta(fit, 'market', r))
        peer = bounded(market + delta(fit, 'industry', r))
        final = peer if holding else bounded(peer + delta(fit, 'lane', r))
        item = {'code': r['code'], 'reportId': r['reportId'], 'industry': r.get('industry'),
                'lane': key(r, 'lane'), 'original': p, 'marketUp': market, 'industryUp': peer, 'calibrated': final}
        if not holding and r.get('baseNet') is not None:
            # A market-wide intercept cannot change the order of the same day's stocks.
            item['industryScore'] = r['baseNet'] + delta(rank, 'industry', r)
            item['score'] = item['industryScore'] + delta(rank, 'lane', r)
        rows.append(item)
    result = {'version': VERSION, 'asOf': decision.isoformat(), 'costBps': cost,
              'market': live[0]['tape'], 'directionFit': fit, 'rankFit': rank, 'rows': rows}
    if not holding:
        result['ranking'] = reorder(rows, live)
        peers = [{**r, 'score': r['industryScore']} if 'industryScore' in r else r for r in rows]
        result['peerRanking'] = reorder(peers, live)
    return result


def valid(value, key, cost):
    if not isinstance(value, dict) or cost is None or value.get('version') != VERSION or value.get('costBps') != cost:
        return False
    try:
        decision = datetime.fromisoformat('T'.join(key))
        market = value['market']
        received = datetime.fromisoformat(market['receivedAt'])
        if (value['asOf'] != decision.isoformat() or not isinstance(value['rows'], list) or not value['rows']
                or received.date() != decision.date() or received > decision
                or market['regime'] not in ('BROAD_UP', 'BROAD_DOWN', 'MIXED')):
            return False
        for field in (['directionFit'] if key[1] == '15:00' else ['directionFit', 'rankFit']):
            if not value[field]['fingerprint'] or datetime.fromisoformat(value[field]['through']) >= decision:
                return False
        for row in value['rows']:
            if not row['code'] or not row['reportId'] or 'lane' not in row or 'industry' not in row:
                return False
            if row['industry'] is not None and not isinstance(row['industry'], dict):
                return False
            for name in ('original', 'marketUp', 'industryUp', 'calibrated'):
                if not 0 <= row[name] <= 1:
                    return False
            for name in ('score', 'industryScore'):
                if name in row and (not isinstance(row[name], (int, float)) or number(row[name]) is None):
                    return False
        return True
    except (KeyError, TypeError, ValueError):
        return False


def ranking_matches(value, live):
    rows = value['rows']
    peers = [{**r, 'score': r['industryScore']} if 'industryScore' in r else r for r in rows]
    return value.get('ranking') == reorder(rows, live) and value.get('peerRanking') == reorder(peers, live)
