"""Chronological shadow comparisons. Rank before joining outcomes, never promote a substitute."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from statistics import fmean

from finscope_market_data.overnight.v2_evidence import DIRECTION, FAMILIES, HISTORY_DAYS, read_panel
from finscope_market_data.overnight.v2_execution import simulate
from finscope_market_data.overnight.v2_ranking import VERSION, study


def pair(rows, ranking, target, k):
    forecasts = {r['code']: r['forecasts'].get(target, {}) for r in rows}
    family = max(FAMILIES, key=lambda f: sum(f in x for x in forecasts.values()))
    ids = {r['code']: r['reportId'] for r in rows}
    common = [x['code'] for x in ranking if ids.get(x['code']) == x['reportId']
              and family in forecasts[x['code']]]
    if len(set(common)) < k or len(set(common)) != len(common):
        return None
    base = sorted(common, key=lambda c: (-forecasts[c][family], c))[:k]
    selected = common[:k]
    outcome = {r['code']: r['labels'][target][1] for r in rows if target in r['labels']}
    result = {'family': family, 'base': base, 'selected': selected, 'poolSize': len(common)}
    missing = sorted(set(base + selected) - outcome.keys())
    if missing:
        return {**result, 'missing': missing}
    return {**result, 'original': fmean(outcome[c] for c in base),
            'shadow': fmean(outcome[c] for c in selected), 'wins': sum(outcome[c] > 0 for c in selected),
            'originalWins': sum(outcome[c] > 0 for c in base)}


def direction_errors(rows, calibration):
    estimates = {v['reportId']: v for v in calibration}
    pairs = []
    for row in rows:
        estimate = estimates.get(row['reportId'])
        if estimate is None or DIRECTION not in row['labels']:
            continue
        y = row['labels'][DIRECTION][1]
        a, b = row['up'], estimate['calibrated']
        pairs.append({'code': row['code'], 'original': (a - y)**2, 'shadow': (b - y)**2,
                      'originalHit': (a >= .5) == y, 'shadowHit': (b >= .5) == y, 'actualUp': y})
    return pairs


def frozen(db, through):
    studies = {}
    for raw, in db.execute("""SELECT payload FROM overnight_automation_job WHERE key>=? AND key<?
        AND json_extract(payload,'$.phase')='PREDICT' AND json_type(payload,'$.shadowStudy')='object'
        ORDER BY json_extract(payload,'$.startedAt'),key""",
        (str(through.date() - timedelta(days=HISTORY_DAYS)), str(through.date() + timedelta(days=1)))):
        job = json.loads(raw)
        value = job['shadowStudy']
        if (value['version'] != VERSION or value['origin'] != 'FORWARD'
                or job['finishedAt'] >= through.isoformat()):
            continue
        key = job['signalDate'], job['cutoff']
        if job['mode'] == 'AFTER_CLOSE_HOLDING':
            combined = studies.setdefault(key, {'direction': {'rows': []}, 'targets': {}})
            combined['direction']['rows'].extend(value.get('direction', {}).get('rows', []))
        else:
            studies[key] = value
    return studies


def evaluate(db, through, *, replay=False):
    stored = {} if replay else frozen(db, through)
    panel = read_panel(db, through) if replay or stored else {}
    daily, directions, books = [], [], []
    samples, errors, plans = defaultdict(list), defaultdict(list), defaultdict(dict)
    for (day, cutoff), rows in sorted(panel.items()):
        decision = datetime.fromisoformat(f'{day}T{cutoff}')
        if len({r['costBps'] for r in rows}) != 1:
            continue
        result = study(panel, decision, rows, rows[0]['costBps']) if replay else stored.get((day, cutoff))
        if not result:
            continue
        entry = {'day': day, 'cutoff': cutoff, 'study': result, 'pairs': []}
        probabilities = result.get('direction', {}).get('rows', [])
        entry['direction'] = direction_errors(rows, probabilities)
        if entry['direction']:
            errors[cutoff].append(entry['direction'])
        for target, estimates in result['targets'].items():
            variants = {'selected': estimates.get('rows', [])}
            if variants['selected'] and 'riskScore' in variants['selected'][0]:
                variants['risk'] = sorted(variants['selected'], key=lambda r: (-r['riskScore'], r['code']))
            for method, ranking in variants.items():
                for k in (1, 3, 5):
                    item = pair(rows, ranking, target, k)
                    if item:
                        entry['pairs'].append({**item, 'method': method, 'target': target, 'k': k})
                        samples[cutoff, target, k, method].append(item)
                        if k == 3 and target == '10:00':
                            plans[cutoff, method][day] = item['selected']
                            plans[cutoff, 'base' if method == 'selected' else 'riskBase'][day] = item['base']
        daily.append(entry)
    for cutoff, days in errors.items():
        directions.append({'cutoff': cutoff, 'days': len(days), 'count': sum(map(len, days)),
                           **{field: fmean(fmean(v[field] for v in g) for g in days)
                              for field in ('original', 'shadow', 'originalHit', 'shadowHit', 'actualUp')}})
    groups = []
    for (cutoff, target, k, method), items in samples.items():
        settled = [i for i in items if 'shadow' in i]
        groups.append({'cutoff': cutoff, 'target': target, 'k': k, 'method': method, 'windows': len(items), 'paired': len(settled),
                       'original': fmean(i['original'] for i in settled) if settled else None,
                       'shadow': fmean(i['shadow'] for i in settled) if settled else None,
                       'winRate': fmean(i['wins'] / k for i in settled) if settled else None,
                       'originalWinRate': fmean(i['originalWins'] / k for i in settled) if settled else None})
    for (cutoff, method), schedule in sorted(plans.items()):
        for capital in (10_000, 100_000):
            account = simulate(db, schedule, cutoff, capital, through)
            if account:
                books.append({'cutoff': cutoff, 'method': method, 'windows': len(schedule), **account})
    summary = {'version': VERSION, 'origin': 'REPLAY' if replay else 'FORWARD', 'through': through.isoformat(),
               'start': min((d['day'] for d in daily), default=None), 'end': max((d['day'] for d in daily), default=None),
               'groups': groups, 'directions': directions,
               'accounts': [{k: v for k, v in b.items() if k not in ('events', 'flags', 'curve')} for b in books]}
    return {'summary': summary, 'windows': daily, 'accounts': books}


def dashboard(store, now):
    with store.connect() as db:
        db.execute('BEGIN')
        result = {'forward': evaluate(db, now)['summary']}
    path = store.path.parent / 'overnight-v2' / 'summary.json'
    if path.is_file():
        replay = json.loads(path.read_bytes())
        if replay.get('version') == VERSION and replay.get('origin') == 'REPLAY':
            result['replay'] = replay
    return result
