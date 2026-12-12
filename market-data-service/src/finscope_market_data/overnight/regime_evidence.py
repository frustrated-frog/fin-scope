"""Freeze weekly estimates against the exact research pool used at decision time."""
import json

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import regime_model as model
from finscope_market_data.overnight.return_distribution import digest


def context(db, decision, report_id, profile, universe):
    previous = previous_session(decision.date())
    if previous is None:
        return None
    row = db.execute("""SELECT a.id, json_extract(p.payload,'$.jointResearch.contextDate'),
            a.profile_key, a.created_at, a.labels_through, json_extract(a.payload,'$.universeFingerprint'),
            json_extract(a.payload,?)
        FROM overnight_prediction p JOIN overnight_joint_artifact a
            ON a.id=json_extract(p.payload,'$.jointResearch.artifactId') WHERE p.id=?""",
        (f'$.context."{previous}"', report_id)).fetchone()
    if not row:
        return None
    identifier, day, key, created, through, pool, raw = row
    if (day != str(previous) or key != profile or pool != universe or not raw
            or not through or not created or not through < created < decision.isoformat()):
        return None
    market = model.market(str(decision.date()), {day: json.loads(raw)})
    if market:
        return {**market, 'artifactId': identifier, 'createdAt': created}
    return None


def predict(db, decision, live, vectors, fitted, source):
    market = None
    rows = []
    for item in live:
        identifier = item['reportId']
        row = {'code': item['code'], 'reportId': identifier}
        rows.append(row)
        if identifier not in vectors:
            row['missing'] = 'FEATURES'
            continue
        tape = context(db, decision, identifier, source['profile'], fitted['universe'])
        if not tape:
            row['missing'] = 'CONTEXT'
            continue
        if market and tape != market:
            raise ValueError('Inconsistent previous-session pool')
        market = tape
        x = vectors[identifier]
        row.update(model.forecast(fitted, market['regime'], x))
        row['featuresDigest'] = digest(x)
    result = {'version': model.VERSION, 'asOf': decision.isoformat(), **source, 'market': market,
              'universe': fitted['universe'], 'audit': fitted['audit'], 'rows': rows}
    return {**result, 'fingerprint': digest(result)}


def valid(value, key):
    if (not value or value.get('version') != model.VERSION or value.get('asOf') != 'T'.join(key) + ':00'
            or not value.get('universe') or not value.get('rows') or not value.get('audit')):
        return False
    if value.get('fingerprint') != digest({k: v for k, v in value.items() if k != 'fingerprint'}):
        return False
    market = value.get('market')
    if market:
        expected = model.market(key[0], {market['date']: {'count': market['count'], 'upShare': market['breadth']}})
        if (not expected or market['regime'] != expected['regime'] or not market['artifactId']
                or market['createdAt'] >= value['asOf']):
            return False
    for row in value['rows']:
        if row.get('missing'):
            if 'up' in row or 'loss' in row:
                return False
            continue
        if not market or not row.get('featuresDigest'):
            return False
        for target, audit in value['audit'].items():
            selected = audit['choices'][market['regime']]['selected']
            estimates = row[target]
            if (selected not in model.ARMS or estimates['adaptive'] != estimates[selected]
                    or not all(0 <= estimates[k] <= 1 for k in model.ARMS)):
                return False
    return True
