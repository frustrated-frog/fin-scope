"""Strict, read-only reconstruction of the original weekly fit for the morning level trial."""
from datetime import datetime
import hashlib
import json
from math import isclose

from finscope_market_data.overnight import continuation, continuation_evidence as evidence
from finscope_market_data.overnight import morning_level, morning_move
from finscope_market_data.overnight.direction_dataset import FEATURES
from finscope_market_data.overnight.return_distribution import digest


def _refit(db, morning):
    row = db.execute("""SELECT profile_key, created_at, labels_through, panel,
            json_extract(payload, '$.closeDirection.features')
        FROM overnight_joint_artifact WHERE id=?
        AND coalesce(json_extract(payload, '$.trainingStatus'), 'COMPLETED')='COMPLETED'""",
                     (morning['artifactId'],)).fetchone()
    source = morning['profile'], morning['createdAt'], morning['labelsThrough']
    if (not row or row[:3] != source or not row[3] or len(row[3]) < 1024
            or not row[4] or json.loads(row[4]) != list(FEATURES)):
        raise ValueError('Missing or incompatible original morning training archive')
    panel = evidence.training_panel(row[3], False, include_open=True)
    data = morning_move.samples(panel, morning['labelsThrough'])
    del panel
    model = morning_move.fit(data, morning['createdAt']) if data is not None else None
    if not model:
        raise ValueError('Insufficient verified morning training history')
    level = morning_level.fit(model, data, morning['createdAt'])
    return model, level, hashlib.sha256(row[3]).hexdigest()


def _predict(db, morning, cost, fitted):
    model, level, panel_id = fitted
    for field, expected in model['audit'].items():
        value = morning.get(field)
        if isinstance(expected, float) and isinstance(value, float):
            if isclose(expected, value, abs_tol=1.e-12, rel_tol=0.):
                continue
        if value != expected:
            raise ValueError(f'Cannot verify morning training field {field}')
    stamp = datetime.fromisoformat(morning['asOf'])
    features = []
    for row in morning['rows']:
        vector = evidence.vector(db, stamp, row, cost)
        if vector is None:
            raise ValueError(f"Missing original morning features at {stamp} for {row['code']}")
        features.append(continuation.inputs(vector))
    raw = model['direction'].predict_proba(continuation.scale(features, model))[:, 1].tolist()
    issued = [r['probability'] for r in morning['rows']]
    corrected = morning_level.probabilities(raw, issued, morning['slope'], level)
    rows = {(r['code'], r['reportId']): p for r, p in zip(morning['rows'], corrected, strict=True)}
    audit = {'artifactId': morning['artifactId'], 'panelId': panel_id, 'slope': morning['slope'],
             'levelSlope': level, 'rawId': digest(raw), 'count': len(rows)}
    return rows, audit


def estimate(db, entries):
    """Reject missing parents, even outside the scoreable intersection, before comparing any lists."""
    models, predictions = {}, {}
    for entry in entries:
        key = entry['day'], entry['cutoff']
        study, window = entry['study'], entry['selectionReview']
        cost = window['costBps']
        if not evidence.morning_matches(study, key, cost):
            raise ValueError('Unverified morning model')
        morning = study['morningMove']
        stamp = f'{key[0]}T{key[1]}:00'
        identity = morning['fingerprint']
        if morning['asOf'] != stamp or identity != window['morningId'] or identity in predictions:
            raise ValueError('Conflicting morning comparison')
        source = tuple(morning[k] for k in ('artifactId', 'profile', 'createdAt', 'labelsThrough'))
        if source not in models:
            models[source] = _refit(db, morning)
        predictions[identity] = _predict(db, morning, cost, models[source])
    return predictions
