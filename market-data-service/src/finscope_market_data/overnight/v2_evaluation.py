"""Chronological shadow comparisons. Rank before joining outcomes, never promote a substitute."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from statistics import fmean

from finscope_market_data.overnight import staged_forecast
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
    estimates = {(v['reportId'], v['code']): v for v in calibration}
    pairs = []
    for row in rows:
        estimate = estimates.get((row['reportId'], row['code']))
        if estimate is None or DIRECTION not in row['labels']:
            continue
        y = row['labels'][DIRECTION][1]
        a, b = row['up'], estimate['calibrated']
        pairs.append({'code': row['code'], 'fallback': estimate.get('fallback', False),
                      'originalUp': a >= .5, 'shadowUp': b >= .5, 'original': (a - y)**2, 'shadow': (b - y)**2,
                      'originalHit': (a >= .5) == y, 'shadowHit': (b >= .5) == y, 'actualUp': y})
    return pairs


def top_three_direction(rows, estimates):
    """Top-three coverage is independent of the absolute 50% threshold."""
    by_id = {(r['reportId'], r['code']): r for r in estimates}
    candidates = [(row, by_id[row['reportId'], row['code']]) for row in rows
                  if not row.get('priorOnly') and (row['reportId'], row['code']) in by_id]
    if len(candidates) < 3:
        return None
    original = sorted(candidates, key=lambda pair: (-pair[0]['up'], pair[0]['code']))[:3]
    selected = sorted(candidates, key=lambda pair: (-pair[1]['calibrated'], pair[0]['code']))[:3]
    pair = {'original': [row['code'] for row, _ in original], 'selected': [row['code'] for row, _ in selected]}
    if all(DIRECTION in row['labels'] for row, _ in original + selected):
        pair['originalUp'] = fmean(row['labels'][DIRECTION][1] for row, _ in original)
        pair['selectedUp'] = fmean(row['labels'][DIRECTION][1] for row, _ in selected)
    return pair


def direction_summary(cutoff, days, picks):
    def daily_mean(field):
        return fmean(fmean(row[field] for row in group) for group in days)

    summary = {'cutoff': cutoff, 'days': len(days), 'count': sum(map(len, days)),
               'fallback': sum(row['fallback'] for group in days for row in group),
               **{k: daily_mean(k) for k in ('original', 'shadow', 'originalHit', 'shadowHit', 'actualUp')}}
    for name in ('original', 'shadow'):
        # Recall is defined only on days with an actual increase.
        recall = [sum(r[name + 'Up'] for r in group if r['actualUp']) / sum(r['actualUp'] for r in group)
                  for group in days if any(r['actualUp'] for r in group)]
        summary[name + 'Recall'] = fmean(recall) if recall else None
        summary['recallDays'] = len(recall)
    if picks:
        settled = [pair for pair in picks if 'selectedUp' in pair]
        summary.update(topWindows=len(picks), topDays=len(settled),
                       originalTop=fmean(p['originalUp'] for p in settled) if settled else None,
                       shadowTop=fmean(p['selectedUp'] for p in settled) if settled else None)
    return summary


def timely_stage(value, key, finished):
    decision = datetime.fromisoformat('T'.join(key))
    deadline = decision.replace(hour=18) if key[1] == '15:00' else decision + timedelta(minutes=5)
    try:
        computed = datetime.fromisoformat(value['computedAt'])
        return (datetime.fromisoformat(value['asOf']) == decision and decision <= computed < deadline
                and computed <= datetime.fromisoformat(finished))
    except (KeyError, TypeError, ValueError):
        return False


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
        staged = value.get('staged') or {}
        if staged.get('version') != staged_forecast.VERSION or not timely_stage(value, key, job['finishedAt']):
            value.pop('staged', None)
        if job['mode'] == 'AFTER_CLOSE_HOLDING':
            combined = studies.setdefault(key, {'direction': {'rows': []}, 'targets': {}})
            combined['direction']['rows'].extend(value.get('direction', {}).get('rows', []))
            if 'staged' in value:
                staged_group = combined.setdefault('staged', {'version': staged_forecast.VERSION, 'direction': {'rows': []}})
                staged_group['direction']['rows'].extend(staged['direction'].get('rows', []))
        else:
            studies[key] = value
    return studies


def rankings(target, estimates, staged):
    variants = {'selected': estimates.get('rows', [])}
    if variants['selected'] and 'riskScore' in variants['selected'][0]:
        variants['risk'] = sorted(variants['selected'], key=lambda r: (-r['riskScore'], r['code']))
    stage_rows = staged.get('targets', {}).get(target, {}).get('rows', [])
    if stage_rows:
        variants['staged'] = stage_rows
        if target != 'OPEN' and len({row['opening'] for row in stage_rows}) > 1:
            variants['gap'] = sorted(stage_rows, key=lambda r: (-r['opening'], r['code']))
    return variants


def evaluate(db, through, *, replay=False):
    stored = {} if replay else frozen(db, through)
    panel = read_panel(db, through) if replay or stored else {}
    if replay:
        staged_forecast.enrich(db, panel)
    daily, directions, books = [], [], []
    picks = defaultdict(list)
    samples, errors, plans = defaultdict(list), defaultdict(list), defaultdict(dict)
    for (day, cutoff), rows in sorted(panel.items()):
        decision = datetime.fromisoformat(f'{day}T{cutoff}')
        if len({r['costBps'] for r in rows}) != 1:
            continue
        result = study(panel, decision, rows, rows[0]['costBps']) if replay else stored.get((day, cutoff))
        if not result:
            continue
        if replay and result.get('stagedError'):
            raise ValueError(f'Staged replay failed at {decision}: {result["stagedError"]}')
        entry = {'day': day, 'cutoff': cutoff, 'study': result, 'pairs': []}
        staged = result.get('staged') or {}
        for method, model in [('direction', result), ('stagedDirection', staged)]:
            probabilities = model.get('direction', {}).get('rows', [])
            if method == 'stagedDirection' and cutoff != '15:00':
                selection = top_three_direction(rows, probabilities)
                if selection:
                    entry['topThreeDirection'] = selection
                    picks[cutoff, method].append(selection)
            entry[method] = direction_errors(rows, probabilities)
            if entry[method]:
                errors[cutoff, method].append(entry[method])
        for target, estimates in result['targets'].items():
            for method, ranking in rankings(target, estimates, staged).items():
                for k in (1, 3, 5):
                    item = pair(rows, ranking, target, k)
                    if item:
                        entry['pairs'].append({**item, 'method': method, 'target': target, 'k': k})
                        samples[cutoff, target, k, method].append(item)
                        if k == 3 and target == '10:00':
                            plans[cutoff, method][day] = item['selected']
                            base_method = 'base' if method == 'selected' else method + 'Base'
                            plans[cutoff, base_method][day] = item['base']
        daily.append(entry)
    staged_directions = []
    for (cutoff, method), days in errors.items():
        series = directions if method == 'direction' else staged_directions
        series.append(direction_summary(cutoff, days, picks[cutoff, method]))
    groups = []
    for (cutoff, target, k, method), items in samples.items():
        settled = [i for i in items if 'shadow' in i]
        gains = [i['shadow'] - i['original'] for i in settled]
        groups.append({'cutoff': cutoff, 'betterDays': sum(x > 0 for x in gains),
                       'worstLeaveOneOut': (sum(gains) - max(gains)) / (len(gains) - 1) if len(gains) > 1 else None,
                       'target': target, 'k': k, 'method': method, 'windows': len(items), 'paired': len(settled),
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
               'groups': groups, 'directions': directions, 'stagedDirections': staged_directions,
               'stagedVersion': staged_forecast.VERSION,
               'accounts': [{k: v for k, v in b.items() if k not in ('events', 'flags', 'curve')} for b in books]}
    return {'summary': summary, 'windows': daily, 'accounts': books}


def dashboard(store, now):
    with store.connect() as db:
        db.execute('BEGIN')
        result = {'forward': evaluate(db, now)['summary']}
    path = store.path.parent / 'overnight-v2' / 'summary.json'
    if path.is_file():
        replay = json.loads(path.read_bytes())
        if (replay.get('version') == VERSION and replay.get('origin') == 'REPLAY'
                and replay.get('stagedVersion', staged_forecast.VERSION) == staged_forecast.VERSION):
            result['replay'] = replay
    return result
