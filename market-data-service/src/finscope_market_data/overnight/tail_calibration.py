"""Calibrate two legs on the same first-settled observations, isolated from the published order."""
from datetime import datetime
from statistics import fmean

import numpy as np

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import staged_forecast
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS, MIN_DAYS, MIN_PEERS, TARGET

VERSION = 'overnight-tail-calibration-v1'
SOURCES = ('JOINT', 'DAILY_MINUTE')
# Fixed units for ridge regularization. Missing values have no within-scan effect.
SCALES = (.01, .01, .01, .01, 5., 1., .5, .15, .2)


def anchors(row, source):
    forecasts = row['forecasts']
    opening = number(forecasts.get('OPEN', {}).get(source))
    end = number(forecasts.get(TARGET, {}).get(source))
    if opening is None or end is None:
        return None, None
    return opening, end - opening


def features(row):
    return [*anchors(row, SOURCES[0]), *anchors(row, SOURCES[1]),
            row.get('scanChange'), row.get('logAmount'), int(row['code'].startswith('3')),
            None if row.get('priorOnly') else row['up'], row.get('downside')]


def design(vectors):
    """Learn spreads separately from the net level. No reference to today's future prices."""
    values = np.asarray(vectors, dtype=float)
    present = np.isfinite(values)
    center = np.where(present, values, 0.).sum(axis=0) / np.maximum(1, present.sum(axis=0))
    relative = np.where(present, np.clip((values - center) / SCALES, -2., 2.), 0.)
    return np.column_stack((np.ones(len(values)), relative))


def inputs(live, cost):
    if (len(live) < MIN_PEERS or len({r['code'] for r in live}) != len(live)
            or len({r['reportId'] for r in live}) != len(live)
            or any(r['costBps'] != cost for r in live)):
        raise ValueError('Invalid calibration cohort')
    return [(r['code'], r['reportId'], features(r)) for r in sorted(live, key=lambda r: r['code'])]


def predict(groups, decision, live, cost):
    if decision.strftime('%H:%M') not in CUTOFFS or len(live) < MIN_PEERS:
        return None
    # Reuse the opening publication and equal entry price checks. A partial day gets no extra weight.
    pairs = [g for g in staged_forecast.increments(groups, decision, TARGET) if len(g) >= MIN_PEERS]
    if len(pairs) < MIN_DAYS:
        return None
    sample = inputs(live, cost)
    evidence, matrices, labels, weights = [], [], [], []
    support = dict.fromkeys(SOURCES, 0)
    for group in pairs:
        if any(row['costBps'] != cost or datetime.fromisoformat(at) >= decision for row, _, at in group):
            raise ValueError('Incompatible calibration history')
        vectors = [features(row) for row, _, _ in group]
        for index, source in enumerate(SOURCES):
            support[source] += int(any(v[2 * index] is not None for v in vectors))
        # Train on gross moves. The prior for no price movement has exactly one round-trip cost.
        targets = [(row['labels']['OPEN'][1] + cost / 10000, move) for row, move, _ in group]
        matrices.append(design(vectors))
        labels.extend(targets)
        weights.extend([1 / len(group)] * len(group))
        evidence.append([(row['reportId'], v, y, at) for (row, _, at), v, y in zip(group, vectors, targets, strict=True)])
    x = np.vstack(matrices)
    weighted = x.T * np.asarray(weights)
    bounded = np.clip(labels, -staged_forecast.MAX_MOVE, staged_forecast.MAX_MOVE)
    beta = np.linalg.solve(weighted @ x + staged_forecast.PRIOR_DAYS * np.eye(x.shape[1]), weighted @ bounded)
    legs = design([v for _, _, v in sample]) @ beta
    rows = []
    for (code, report_id, _), (opening, change) in zip(sample, legs.tolist(), strict=True):
        opening -= cost / 10000
        rows.append({'code': code, 'reportId': report_id, 'opening': opening,
                     'increment': change, 'expected': opening + change})
    value = {'version': VERSION, 'target': TARGET, 'asOf': decision.isoformat(), 'costBps': float(cost),
             'days': len(pairs), 'samples': len(labels), 'sourceDays': support,
             'through': max(at for group in pairs for _, _, at in group),
             'trainingId': digest(evidence), 'inputId': digest(sample), 'coefficients': beta.tolist(), 'rows': rows}
    return {**value, 'fingerprint': digest(value)}


def matches(value, key, live, cost):
    try:
        decision = datetime.fromisoformat('T'.join(key))
        sample = inputs(live, cost)
        return (key[1] in CUTOFFS and value['version'] == VERSION and value['target'] == TARGET
                and value['asOf'] == decision.isoformat() and value['costBps'] == cost
                and datetime.fromisoformat(value['through']) < decision and value['days'] >= MIN_DAYS
                and value['samples'] >= MIN_PEERS * value['days'] and value['inputId'] == digest(sample)
                and value['fingerprint'] == digest({k: v for k, v in value.items() if k != 'fingerprint'})
                and all(row['code'] == code and row['reportId'] == report_id
                        and number(row['expected']) is not None and row['expected'] == row['opening'] + row['increment']
                        for row, (code, report_id, _) in zip(value['rows'], sample, strict=True)))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
