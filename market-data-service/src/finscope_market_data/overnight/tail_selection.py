"""One next-session 10:00 ranking for the original tail scan, independent of order qualification."""
from datetime import datetime
from math import isfinite
from statistics import fmean

import numpy as np
from scipy.stats import rankdata

from finscope_market_data.overnight import return_distribution
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD

VERSION = 'overnight-tail-selection-v1'
TARGET = '10:00'
CUTOFFS = ('14:30', '14:45')
RETURN_WEIGHT = 2
MIN_PEERS = 6
MIN_DAYS = 8


def ranked(records):
    """Equal values share a midrank. A tie in the weighted sum favors the higher hit estimate."""
    def ranks(field):
        return rankdata([-round(r[field], 8) for r in records], method='average').tolist()

    rows = []
    for row, net, hit in zip(records, ranks('returnSignal'), ranks('profitSignal'), strict=True):
        rows.append({**row, 'returnRank': net, 'profitRank': hit, 'points': RETURN_WEIGHT * net + hit})
    rows.sort(key=lambda r: (r['points'], r['profitRank'], r['code']))
    rank, last = 0, None
    for index, row in enumerate(rows, 1):
        key = row['points'], row['profitRank']
        if key != last:
            rank, last = index, key
        row['rank'] = rank
    return rows


def adjusted(rows, groups):
    """Pool the conditional forest with a location-shifted empirical distribution.

    Only the within-scan return spread shifts historical returns. Shrinking that second
    distribution toward mirrored returns preserves mass at zero and coherent loss/profit tails.
    """
    y = np.array([value for group in groups for _, value, _ in group])
    weights = np.array([1 / (len(groups) * len(group)) for group in groups for _ in group])
    neutral_profit = float(weights @ (y != 0)) / 2
    neutral_loss = float(weights @ (abs(y) >= -LOSS_THRESHOLD)) / 2
    share = len(groups) / (len(groups) + return_distribution.PRIOR_DAYS)
    center = fmean(r['returnSignal'] for r in rows)
    for row in rows:
        shifted = y + (row['returnSignal'] - center)
        profit = share * float(weights @ (shifted > 0)) + (1 - share) * neutral_profit
        loss = share * float(weights @ (shifted <= LOSS_THRESHOLD)) + (1 - share) * neutral_loss
        yield {**row, 'expected': (row['rawExpected'] + share * float(weights @ shifted)) / 2,
               'profit': (row['profitSignal'] + profit) / 2, 'loss': (row['rawLoss'] + loss) / 2}


def inputs(live, study):
    distribution = study['distribution']
    fit = distribution['targets'][TARGET]
    net = study['targets'][TARGET]
    if any(fit[key] != net[key] for key in ('days', 'samples', 'through', 'fingerprint')):
        raise ValueError('Selection training sets differ')
    by_id = {(r['reportId'], r['code']): r for r in fit['rows']}
    estimates = {(r['reportId'], r['code']): r['expected'] for r in net['rows']}
    keys = {(r['reportId'], r['code']) for r in live}
    if (keys != by_id.keys() or keys != estimates.keys()
            or len({len(live), len({r['code'] for r in live}), len({r['reportId'] for r in live}),
                    len(fit['rows']), len(net['rows'])}) != 1):
        raise ValueError('Selection cohorts differ')
    records = []
    for row in live:
        key = row['reportId'], row['code']
        raw = by_id[key]
        prior = bool(row.get('priorOnly'))
        if (row['costBps'] != study['costBps'] or raw['direction'] != (None if prior else row['up'])
                or not all(isfinite(v) for v in (estimates[key], raw['profit'], raw['expected'], raw['loss']))
                or min(raw['profit'], raw['loss']) < 0 or raw['profit'] + raw['loss'] > 1 + 1e-10):
            raise ValueError('Inconsistent or invalid selection inputs')
        records.append({'code': row['code'], 'reportId': row['reportId'], 'priorOnly': prior,
                        'returnSignal': estimates[key], 'profitSignal': raw['profit'],
                        'rawExpected': raw['expected'], 'rawLoss': raw['loss']})
    return records


def predict(groups, live, study):
    decision = datetime.fromisoformat(study['asOf'])
    key = str(decision.date()), decision.strftime('%H:%M')
    fit = study['distribution']['targets'][TARGET]
    if (key[1] not in CUTOFFS or len(groups) < MIN_DAYS or len(live) < MIN_PEERS
            or not fit.get('rows') or not study['targets'][TARGET].get('rows')):
        return None
    if (len(groups) != fit['days'] or any(len(group) < MIN_PEERS for group in groups)
            or any(r['costBps'] != study['costBps'] or datetime.fromisoformat(at) >= decision
                   for group in groups for r, _, at in group)
            or not return_distribution.valid(study['distribution'], key, study['costBps'])):
        raise ValueError('Invalid selection evidence')
    rows = ranked(list(adjusted(inputs(live, study), groups)))
    if rows[0]['rank'] == rows[-1]['rank']:
        return None
    value = {'version': VERSION, 'asOf': study['asOf'], 'costBps': study['costBps'], 'target': TARGET,
             'returnWeight': RETURN_WEIGHT, 'lossThreshold': LOSS_THRESHOLD,
             'days': fit['days'], 'samples': fit['samples'], 'through': fit['through'],
             'distributionId': study['distribution']['fingerprint'], 'rows': rows}
    return {**value, 'fingerprint': return_distribution.digest(value)}


def valid(value, key, cost):
    try:
        decision = datetime.fromisoformat('T'.join(key))
        rows = value['rows']
        return (key[1] in CUTOFFS and value['version'] == VERSION and value['target'] == TARGET
                and datetime.fromisoformat(value['asOf']) == decision and value['costBps'] == cost
                and datetime.fromisoformat(value['through']) < decision and value['days'] >= MIN_DAYS
                and value['lossThreshold'] == LOSS_THRESHOLD and value['returnWeight'] == RETURN_WEIGHT
                and value['fingerprint'] == return_distribution.digest({k: v for k, v in value.items() if k != 'fingerprint'})
                and len(rows) >= MIN_PEERS and rows == ranked(rows) and rows[0]['rank'] != rows[-1]['rank']
                and len({r['code'] for r in rows}) == len(rows) == len({r['reportId'] for r in rows})
                and all(isfinite(r['expected']) and min(r['profit'], r['loss']) >= 0
                        and r['profit'] + r['loss'] <= 1 + 1e-10 for r in rows))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def matches(study, live, key):
    value = study.get('selection')
    if not value or not live:
        return False
    cost = live[0]['costBps']
    try:
        if (not valid(value, key, cost) or not return_distribution.valid(study['distribution'], key, cost)
                or value['distributionId'] != study['distribution']['fingerprint']):
            return False
        fit = study['distribution']['targets'][TARGET]
        if (study['costBps'] != cost or datetime.fromisoformat(study['asOf']) != datetime.fromisoformat('T'.join(key))
                or any(value[field] != fit[field] for field in ('days', 'samples', 'through'))):
            return False
        records = ranked(inputs(live, study))
        return all(all(item[k] == row[k] for k in item) for item, row in zip(records, value['rows'], strict=True))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
