"""14:45 experiment based solely on archived, pre-decision scans and original forecasts."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from statistics import median

import numpy as np
from sklearn.linear_model import Ridge

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.continuation_evidence import reorder
from finscope_market_data.overnight.scanner import MAX_QUOTE_AGE
from finscope_market_data.overnight.v2_evidence import DIRECTION, FAMILIES

VERSION = 'overnight-scan-path-v2'
CUTOFF = '14:45'
TARGET = '10:00'
MIN_OVERLAP = 50
CONTROL = 'scanControl'
METHOD = 'scanPath'


def scan(db, day, slot):
    key = f'{day}|SCAN|{slot}'
    record = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
    if not record:
        return None
    return checked_scan(json.loads(record[0]), day, slot)


def checked_scan(job, day, slot):
    key = f'{day}|SCAN|{slot}'
    at = job.get('snapshotAt', '')
    start = '14:20' if slot == '14:30' else '14:40'
    if (job.get('key') != key or job.get('signalDate') != day or job.get('cutoff') != slot
            or job.get('mode') != 'TAIL_ENTRY' or job.get('phase') != 'DISCOVER'
            or job.get('sourceCode') not in ('TENCENT_LIVE', 'EASTMONEY_LIVE')
            or job.get('status') != 'COMPLETED'
            or not f'{day}T{start}' <= job.get('startedAt', '') <= at <= job.get('finishedAt', '') < f'{day}T{slot}'):
        return None
    rows = {}
    observations = job.get('observations', [])
    counts = Counter(r.get('instrumentCode') for r in observations)
    for row in observations:
        code = row.get('instrumentCode')
        change, amount = number(row.get('changePct')), number(row.get('amount'))
        try:
            age = (datetime.fromisoformat(at) - datetime.fromisoformat(row['quoteAt'])).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
        if (code and counts[code] == 1 and change is not None and change > -100 and amount and amount > 0
                and 0 <= age <= MAX_QUOTE_AGE):
            rows[code] = row
    return {'source': job['sourceCode'], 'through': job['finishedAt'], 'rows': rows}


def same_source_checks(db, day, rows):
    """Collect same-feed changes separately. These observations must not enter the frozen model."""
    decision = datetime.fromisoformat(day + 'T14:45')
    for row in rows:
        row.pop('sameSource', None)
    if not any((row.get('scanQuote') or {}).get('price') for row in rows):
        return
    for suffix in ('CHECK', 'FINAL'):
        key = f'{day}|PREWARM|14:45|{suffix}'
        record = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
        if not record:
            continue
        job = json.loads(record[0])
        if (job.get('key') != key or job.get('mode') != 'TAIL_ENTRY' or job.get('signalDate') != day
                or job.get('cutoff') != CUTOFF or job.get('phase') != 'PREWARM' or job.get('status') != 'COMPLETED'
                or not day + 'T14:43' <= job.get('startedAt', '') <= job.get('finishedAt', '') < decision.isoformat()):
            continue
        for row in rows:
            first = row.get('scanQuote') or {}
            last = (job.get('verified') or {}).get(row['code']) or {}
            if (not first.get('source') or first['source'] != last.get('source')
                    or last.get('instrumentCode') != row['code']):
                continue
            prices = [number(q.get(k)) for q in (first, last) for k in ('price', 'amount')]
            if any(v is None or v <= 0 for v in prices) or last['amount'] <= first['amount']:
                continue
            try:
                age = (decision - datetime.fromisoformat(last['quoteAt'])).total_seconds()
                if (not 0 < age <= MAX_QUOTE_AGE or not day < first['at'] <= first['receivedAt']
                        <= row['market']['receivedAt'] < last['quoteAt'] <= last['receivedAt'] <= job['finishedAt']
                        or last['receivedAt'] < job['startedAt']
                        or last['quoteAt'] <= row.get('sameSource', {}).get('end', '')):
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            row['sameSource'] = {'source': first['source'], 'start': first['at'], 'end': last['quoteAt'],
                                 'through': job['finishedAt'], 'move': last['price'] / first['price'] - 1,
                                 'turnoverShare': 1 - first['amount'] / last['amount']}


def enrich(db, panel):
    """Join by instrument, including rejected names in the peer benchmark. Never read revised bars."""
    for (day, cutoff), rows in panel.items():
        if cutoff != CUTOFF:
            continue
        same_source_checks(db, day, rows)
        first, last = scan(db, day, '14:30'), scan(db, day, CUTOFF)
        common = {}
        if first and last:
            for code in first['rows'].keys() & last['rows'].keys():
                a, b = first['rows'][code], last['rows'][code]
                if b['amount'] > a['amount'] and a['quoteAt'] < b['quoteAt']:
                    common[code] = ((100 + b['changePct']) / (100 + a['changePct']) - 1,
                                    1 - a['amount'] / b['amount'])
        if len(common) >= MIN_OVERLAP:
            center = median(v[0] for v in common.values())
            turnover = median(v[1] for v in common.values())
        family = max(FAMILIES, key=lambda f: sum(f in r['forecasts'].get(TARGET, {}) for r in rows))
        for row in rows:
            row['scanBase'] = number(row['forecasts'].get(TARGET, {}).get(family))
            row.pop('path', None)
            row['pathReason'] = 'NO_SCAN' if not first or not last else 'SMALL_OVERLAP'
            if len(common) < MIN_OVERLAP:
                continue
            code = row['code']
            if code not in common:
                row['pathReason'] = 'UNPAIRED_QUOTE'
                continue
            quote, market = row.get('scanQuote'), row.get('market')
            a, b = first['rows'][code], last['rows'][code]
            if (not quote or not market or not -1 < market['drawdown'] <= 0 or quote['return'] <= -1
                    or not a['quoteAt'] < quote['at'] <= market['receivedAt'] < b['quoteAt'] < day + 'T14:45'):
                row['pathReason'] = 'NO_MIDPOINT'
                continue
            move, share = common[code]
            late = (1 + b['changePct'] / 100) / (1 + quote['return']) - 1
            # Estimate distance to the high known at the midpoint. A later high is not observable here.
            row['path'] = {'move': move, 'relative': move - center, 'lastMove': late,
                           'vsEarlierHigh': (1 + market['drawdown']) * (1 + late) - 1,
                           'turnoverShare': share, 'turnoverRatio': share / turnover, 'peers': len(common),
                           'sources': [first['source'], last['source']], 'through': last['through'],
                           'observed': [a['quoteAt'], quote['at'], b['quoteAt']]}
            row.pop('pathReason')


def inputs(row, paths):
    market, path = row['market'], row['path']
    joint = number(row['forecasts'].get(TARGET, {}).get('JOINT'))
    risk = number(row.get('downside'))
    # Both arms share the same dated sample, scaling, regularization and frozen baseline estimates.
    x = [(row['up'] - .5) / .1, (joint or 0) / .01, (risk - .2) / .15 if risk is not None else 0,
         market['relative'] / .05, market['drawdown'] / .025, (market['breadth'] - .5) / .25]
    if paths:
        strength = path['relative'] / .02
        activity = np.log(np.clip(path['turnoverRatio'], .1, 10))
        x.extend([strength, path['lastMove'] / .01, path['vsEarlierHigh'] / .025,
                  activity, strength * activity, max(0., strength) * min(0., path['lastMove'] / .01)])
    return np.clip(x, -3., 3.)


def training(groups, minimum, direction):
    selected, evidence = [], []
    for group in groups:
        valid = [(row, y, at) for row, y, at in group
                 if row.get('path') and (direction or row.get('scanBase') is not None)]
        if len(valid) < minimum:
            continue
        selected.append(valid)
        evidence.append([(r['reportId'], inputs(r, True).tolist(), r['path'], r['up'], r['scanBase'], y, at)
                         for r, y, at in valid])
    digest = hashlib.sha256(json.dumps(evidence, allow_nan=False, sort_keys=True).encode()).hexdigest()
    return selected, {'days': len(selected), 'samples': sum(map(len, selected)), 'fingerprint': digest,
                      'through': max((at for group in selected for _, _, at in group), default=None)}


def fit(groups, paths, direction):
    blocks, labels, weights = [], [], []
    for group in groups:
        x = np.asarray([inputs(row, paths) for row, _, _ in group])
        residual = np.asarray([value - (r['up'] if direction else r['scanBase']) for r, value, _ in group])
        if not direction:
            residual = np.clip(residual, -.08, .08)
        # Estimate relative corrections only. Do not infer tomorrow's market drift from a few days.
        blocks.append(x - x.mean(axis=0))
        labels.append(residual - residual.mean())
        weights.extend([1 / len(group)] * len(group))
    # Unit total weight per day. Shrink toward zero correction on a one-month scale.
    model = Ridge(alpha=20, fit_intercept=False)
    return model.fit(np.vstack(blocks), np.concatenate(labels), sample_weight=np.asarray(weights))


def predict(groups, decision, live, cost, minimum_days, minimum_peers):
    if decision.strftime('%H:%M') != CUTOFF or len(live) < minimum_peers:
        return None
    directions, direction_info = training(groups[DIRECTION], minimum_peers, True)
    returns, rank_info = training(groups[TARGET], minimum_peers, False)
    if (min(len(directions), len(returns)) < minimum_days
            or len({y for group in directions for _, y, _ in group}) < 2):
        return None
    result = {'version': VERSION, 'asOf': decision.isoformat(), 'costBps': cost,
              'directionFit': direction_info, 'rankFit': rank_info, 'minimumDays': minimum_days,
              'minimumPeers': minimum_peers, 'count': len(live)}
    matched = [row for row in live if row.get('path')]
    for method in (METHOD, CONTROL):
        paths = method == METHOD
        changes = {}
        if len(matched) >= minimum_peers:
            x = np.asarray([inputs(row, paths) for row in matched])
            x -= x.mean(axis=0)
            up = fit(directions, paths, True).predict(x)
            net = fit(returns, paths, False).predict(x)
            changes = {row['reportId']: (float(a), float(b)) for row, a, b in zip(matched, up, net)}
        rows = []
        for row in live:
            item = {'reportId': row['reportId'], 'code': row['code'], 'fallback': row['reportId'] not in changes,
                    'original': row['up'], 'calibrated': row['up']}
            if paths and row.get('sameSource'):
                item['sameSource'] = row['sameSource']
            if not item['fallback']:
                delta, net_delta = changes[row['reportId']]
                item['calibrated'] = min(1., max(0., row['up'] + delta))
                if row.get('scanBase') is not None:
                    item['score'] = row['scanBase'] + net_delta
                if paths:
                    item['path'] = row['path']
            else:
                item['reason'] = row.get('pathReason', 'SMALL_COHORT')
            rows.append(item)
        result[method] = {'direction': {'rows': rows}, 'ranking': reorder(rows, live)}
    return result


def compatible(result, decision, live, cost):
    """A missing or mismatched frozen arm invalidates the comparison, never just the worse arm."""
    if (not result or result.get('version') != VERSION or decision.strftime('%H:%M') != CUTOFF
            or result.get('asOf') != decision.isoformat() or result.get('costBps') != cost
            or result.get('count') != len(live)):
        return False
    try:
        for name in ('directionFit', 'rankFit'):
            fit_info = result[name]
            if (fit_info['days'] < result['minimumDays'] or not fit_info['fingerprint']
                    or datetime.fromisoformat(fit_info['through']) >= decision):
                return False
        identities = {(r['code'], r['reportId']): r['up'] for r in live}
        if len(identities) != len(live):
            return False
        fallback = None
        for method in (METHOD, CONTROL):
            arm = result[method]
            rows = arm['direction']['rows']
            if (len(rows) != len(live) or {(r['code'], r['reportId']): r['original'] for r in rows} != identities
                    or arm['ranking'] != reorder(rows, live)):
                return False
            missing = {r['code'] for r in rows if r['fallback']}
            if fallback is not None and fallback != missing:
                return False
            fallback = missing
            for row in rows:
                if not 0 <= row['calibrated'] <= 1:
                    return False
                if row['fallback'] and (row['original'] != row['calibrated'] or 'score' in row or not row.get('reason')):
                    return False
        for row in result[METHOD]['direction']['rows']:
            if not row['fallback']:
                path = row['path']
                a, b, c = path['observed']
                if (not str(decision.date()) < a < b < c <= path['through'] < decision.isoformat()
                        or path['peers'] < MIN_OVERLAP or len(path['sources']) != 2):
                    return False
    except (KeyError, TypeError, ValueError):
        return False
    return True
