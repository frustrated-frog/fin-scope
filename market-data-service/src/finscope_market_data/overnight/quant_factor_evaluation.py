"""Paired equal-weight top-three price-proxy returns on archived selection windows."""
from collections import defaultdict
from datetime import timedelta
from statistics import fmean
import json

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.quant_factors import VERSION, visible_window


def evaluate_windows(directory, store, through):
    start = through.date() - timedelta(days=27)
    groups = defaultdict(list)
    with store.connect() as db:
        # One consistent read of completed jobs, immutable predictions and their latest settlements.
        db.execute('BEGIN')
        jobs = db.execute("""SELECT payload FROM overnight_automation_job
            WHERE key>=? AND key<? AND key LIKE '%|TAIL|%' ORDER BY key""",
            (str(start), str(through.date() + timedelta(days=1))))
        for (payload,) in jobs:
            job = json.loads(payload)
            window = visible_window(directory, job)
            if (not window or window['version'] != VERSION or window['origin'] not in ('REPLAY', 'FORWARD')
                    or window['eligibleCount'] < 3):
                continue
            groups[window['origin'], job['cutoff']].append(paired_returns(db, window['rows']))
    metrics = []
    for (origin, cutoff), windows in sorted(groups.items()):
        for target in ('10:00', 'CLOSE'):
            samples = [w[target] for w in windows if target in w]
            metrics.append({'origin': origin, 'cutoff': cutoff, 'target': target,
                            'windows': len(windows), 'paired': len(samples),
                            'changed': sum(w['changed'] for w in samples),
                            'base': fmean(w['base'] for w in samples) if samples else None,
                            'quant': fmean(w['quant'] for w in samples) if samples else None,
                            'delta': fmean(w['quant'] - w['base'] for w in samples) if samples else None})
    return {'version': VERSION, 'start': str(start), 'end': str(through.date()), 'groups': metrics}


def paired_returns(db, rows, *, targets=('10:00', 'CLOSE')):
    base = {r['reportId'] for r in rows if r['baseRank'] in (1, 2, 3)}
    quant = {r['reportId'] for r in rows if r['quantRank'] in (1, 2, 3)}
    ids = sorted((base | quant) - {None})
    if None in base | quant or len(base) != 3 or len(quant) != 3:
        return {}
    slots = ','.join('?' for _ in ids)
    outcomes = db.execute(f"""SELECT p.id, json_extract(p.payload,'$.costBps'), o.payload
        FROM overnight_prediction p LEFT JOIN overnight_outcome o ON o.prediction_id=p.id
        AND o.observed_at=(SELECT MAX(observed_at) FROM overnight_outcome WHERE prediction_id=p.id)
        WHERE p.id IN ({slots})""", ids).fetchall()
    if len(outcomes) != len(ids) or len({r[1] for r in outcomes}) != 1 or outcomes[0][1] is None:
        return {}
    returns = {key: {t['target']: number(t.get('actualNetReturn')) for t in json.loads(raw)['targets']}
               for key, _, raw in outcomes if raw}
    measured = {}
    for target in targets:
        if all(returns.get(key, {}).get(target) is not None for key in ids):
            measured[target] = {'base': fmean(returns[k][target] for k in base),
                                'quant': fmean(returns[k][target] for k in quant), 'changed': base != quant}
    return measured
