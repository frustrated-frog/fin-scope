"""Seal a separate weekly ranking after both tail windows, before observing the next open."""
from datetime import datetime, timedelta
import json

import numpy as np

from finscope_market_data.overnight import continuation, continuation_evidence, morning_pairwise, morning_pool
from finscope_market_data.overnight import morning_rank_model
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS

VERSION = 'overnight-morning-rank-forward-v1'


def cohort(signal, studies, cost):
    """Both original cohorts must be intact, from this day and charged the same cost."""
    merged = {}
    for cut in CUTOFFS:
        study = studies[cut]
        decision = datetime.fromisoformat(f'{signal}T{cut}')
        if (study['costBps'] != cost or datetime.fromisoformat(study['asOf']) != decision
                or not decision <= datetime.fromisoformat(study['computedAt']) < decision + timedelta(minutes=5)
                or not morning_pool.matches(study) or datetime.fromisoformat(study['morningPool']['asOf']) != decision
                or not continuation_evidence.morning_matches(study, (signal, cut), cost)):
            raise ValueError('Unverified morning ranking cohort')
        for row in study['morningPool']['rows']:
            merged[row['code']] = dict(code=row['code'], reportId=row['reportId'], cutoff=cut, trial=row['probability'])
    return [merged[code] for code in sorted(merged)]


def _order(rows, vectors, model):
    if not rows or {r['code'] for r in rows} != vectors.keys():
        raise ValueError('Different morning ranking inputs')
    keys = [(r['code'], r['cutoff']) for r in rows]
    data = np.asarray([continuation.inputs(vectors[r['code']]) for r in rows])
    selected, status, _ = morning_pairwise.choose(rows, (keys, morning_pairwise.standardize(data)), model)
    return dict(status=status, selected=sorted(selected))


def _decision(signal, studies, cost, release, vectors, rows):
    order = _order(rows, vectors, release['model'])
    return dict(version=VERSION, origin='FORWARD', eligible=False, day=signal, costBps=cost, release=release,
                parents={cut: studies[cut]['morningPool']['fingerprint'] for cut in CUTOFFS},
                vectors=vectors, **order)


def first_study(db, signal):
    """Both forward comparisons require the first prediction to be saved in its own window."""
    first = CUTOFFS[0]
    key = f'{signal}|TAIL|{first}'
    item = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
    if not item:
        return None
    job = json.loads(item[0])
    if (job['key'] != key or job['status'] != 'COMPLETED' or job['phase'] != 'PREDICT'
            or job['mode'] != 'TAIL_ENTRY' or job['signalDate'] != signal or job['cutoff'] != first
            or not job.get('shadowStudy') or not job['shadowStudy'].get('morningPool')):
        return None
    prior = job['shadowStudy']
    deadline = datetime.fromisoformat(f'{signal}T{first}') + timedelta(minutes=5)
    if not datetime.fromisoformat(prior['computedAt']) <= datetime.fromisoformat(job['finishedAt']) < deadline:
        return None
    return prior


def capture(store, decision, current, clock):
    """No inference, extra requests or price lookups if a research release was not prepared."""
    if (decision.strftime('%H:%M:%S') != CUTOFFS[-1] + ':00' or current.get('origin') != 'FORWARD'
            or 'morningPool' not in current):
        return None
    release = morning_rank_model.load(store.path, decision.date())
    if not release:
        return None
    signal, cost = str(decision.date()), current['costBps']
    with store.connect() as db:
        db.execute('BEGIN')
        prior = first_study(db, signal)
        if not prior:
            return None
        studies = {CUTOFFS[0]: prior, CUTOFFS[-1]: current}
        rows = cohort(signal, studies, cost)
        vectors = {}
        for row in rows:
            as_of = datetime.fromisoformat(f"{signal}T{row['cutoff']}")
            vector = continuation_evidence.vector(db, as_of, row, cost)
            if vector is None:
                raise ValueError('Missing original morning ranking features')
            vectors[row['code']] = vector
    value = _decision(signal, studies, cost, release, vectors, rows)
    recorded = clock()
    if not datetime.fromisoformat(current['computedAt']) <= recorded < decision + timedelta(minutes=5):
        return None
    value['sealedAt'] = recorded.isoformat()
    return {**value, 'fingerprint': digest(value)}


def verified(value, signal, studies, cost):
    """Recheck embedded features and weights without consulting a later model or bar cache."""
    day = datetime.fromisoformat(f'{signal}T{CUTOFFS[-1]}')
    sealed = datetime.fromisoformat(value['sealedAt'])
    if (not datetime.fromisoformat(studies[CUTOFFS[-1]]['computedAt']) <= sealed < day + timedelta(minutes=5)
            or not morning_rank_model.valid(value['release'], day.date())):
        raise ValueError('Invalid morning ranking time or release')
    rows = cohort(signal, studies, cost)
    expected = _decision(signal, studies, cost, value['release'], value['vectors'], rows)
    expected['sealedAt'] = value['sealedAt']
    if value != {**expected, 'fingerprint': digest(expected)}:
        raise ValueError('Invalid sealed morning ranking')
    return rows


def timely(job, through, *, field='morningRank'):
    """An independently timestamped comparison must be saved within the later tail window."""
    try:
        current = job['shadowStudy']
        late = datetime.fromisoformat(f"{job['signalDate']}T{CUTOFFS[-1]}")
        stamped = datetime.fromisoformat(current[field]['sealedAt'])
        end = datetime.fromisoformat(job['finishedAt'])
        return (job['mode'] == 'TAIL_ENTRY' and job['cutoff'] == CUTOFFS[-1] and job['status'] == 'COMPLETED'
                and job['key'] == f"{job['signalDate']}|TAIL|{CUTOFFS[-1]}"
                and late <= datetime.fromisoformat(current['computedAt']) <= stamped <= end
                and end < min(through, late + timedelta(minutes=5)))
    except (KeyError, TypeError, ValueError):
        return False
