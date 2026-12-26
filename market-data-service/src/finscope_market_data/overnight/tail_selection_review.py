"""Evaluate the displayed 10:00 board on fixed cohorts before joining next-day observations."""
from collections import Counter, defaultdict
from datetime import date, datetime
import json
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import continuation_evidence, morning_move, morning_pool
from finscope_market_data.overnight import morning_market_review, morning_rank_review, source_comparison
from finscope_market_data.overnight import tail_benchmark, tail_calibration, tail_selection as model
from finscope_market_data.overnight.joint_learning import LOSS_THRESHOLD
from finscope_market_data.overnight.v2_execution import simulate

HOLDOUT_START = '2026-12-14'
HOLDOUT_END = '2026-12-18'
ARMS = ('original', 'selected')
LIMITS = (1, 3, 6)


def reference(db, key):
    # Reuse the dashboard's cross-arm coverage rule, including predictions for additional stocks.
    raw = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?',
                     (f'{key[0]}|TAIL|{key[1]}',)).fetchone()
    if not raw:
        return None, []
    job = json.loads(raw[0])
    names = {r['instrumentCode']: r.get('instrumentName') for r in job.get('candidates', [])}
    base = list(names)
    cohorts = job.get('sourceCohorts') or {'base': base, 'expanded': base}
    results = job['results']
    source_comparison.enrich_archived(db, results)
    by_code = {r['instrumentCode']: r for r in results + job.get('extraResults', [])
               if r.get('evidenceKind') == 'FORWARD'}
    family, order, _ = source_comparison.ranked_arms(cohorts, by_code, names, model.TARGET)
    tail_benchmark.add_factors(job, order)
    return family if order else None, order


def reference_matches(family, original, live):
    """The visible base order must survive the join without dropping or replacing a stock."""
    accepted = {r['code']: r for r in live}
    seen = set()
    previous = float('inf')
    for row in original:
        code, forecast = row['code'], number(row.get('expected'))
        frozen = accepted.get(code)
        if (not frozen or code in seen or frozen['reportId'] != row.get('reportId')
                or forecast is None or forecast > previous
                or frozen['forecasts'].get(model.TARGET, {}).get(family) != forecast):
            return False
        seen.add(code)
        previous = forecast
    return True


def leaders(order, field, limit):
    """Split the remaining weight equally over all tied names for the sensitivity analysis only."""
    threshold = order[limit - 1][field]
    first = [r['code'] for r in order[:limit] if r[field] != threshold]
    tied = [r['code'] for r in order if r[field] == threshold]
    share = (limit - len(first)) / (len(tied) * limit)
    return {**dict.fromkeys(first, 1 / limit), **dict.fromkeys(tied, share)}


def plan(original, selected, limit, *, shared=True):
    if shared:
        common = {r['code'] for r in original} & {r['code'] for r in selected}
        original = [r for r in original if r['code'] in common]
        selected = [r for r in selected if r['code'] in common]
    if min(len(original), len(selected)) < max(model.MIN_PEERS, limit + 1):
        return {'status': 'SHORT'}
    lists = {'original': leaders(original, 'expected', limit), 'selected': leaders(selected, 'rank', limit)}
    return {'status': 'TIED' if any(len(v) > limit for v in lists.values()) else 'OPEN', 'lists': lists}


def settle(pair, outcomes):
    if not pair.get('lists'):
        return
    required = set().union(*pair['lists'].values())
    missing = sorted(required - outcomes.keys())
    if missing:
        pair['missing'] = missing
        return
    pair['metrics'] = {}
    for arm, weights in pair['lists'].items():
        pair['metrics'][arm] = {
            'profit': sum(w * (outcomes[c] > 0) for c, w in weights.items()),
            'net': sum(w * outcomes[c] for c, w in weights.items()),
            'loss': sum(w * (outcomes[c] <= LOSS_THRESHOLD) for c, w in weights.items())}
    if pair['status'] == 'OPEN':
        pair['status'] = 'PAIRED'


def missing_reason(db, row, day, through):
    # Keep missing prices separate from an unreached exit. Only inspect snapshots visible at the audit clock.
    if row.get('actionKnownAt') and datetime.fromisoformat(row['actionKnownAt']) < through:
        return 'EX_DATE'
    target_day = next_session(date.fromisoformat(day))
    if not target_day:
        return 'NO_CALENDAR'
    last = db.execute('''SELECT observed_at,payload FROM overnight_outcome
        WHERE prediction_id=? AND observed_at<? ORDER BY observed_at DESC LIMIT 1''',
        (row['reportId'], through.isoformat())).fetchone()
    reasons = (json.loads(last[1]).get('missingReasons') or []) if last else []
    if 'ENTRY_NOT_EXECUTABLE' in reasons:
        return 'ENTRY_NOT_EXECUTABLE'
    maturity = datetime.fromisoformat(f'{target_day}T{model.TARGET}')
    if through <= maturity:
        return 'NOT_DUE'
    if not last or datetime.fromisoformat(last[0]) < maturity:
        return 'NOT_OBSERVED'
    if 'ENTRY_DATA_MISSING' in reasons:
        return 'ENTRY_DATA_MISSING'
    if f'{model.TARGET}:EXIT_UNVERIFIED' in reasons:
        return 'EXIT_UNVERIFIED'
    if f'{model.TARGET}:DATA_MISSING_OR_NOT_DUE' in reasons:
        return 'EXIT_DATA_MISSING'
    return 'NOT_OBSERVED'


def settlement_changes(db, rows, outcomes, through):
    """Compare each first published target to the last snapshot visible at the audit clock."""
    changes = {}
    for row in rows:
        code = row['code']
        if code not in outcomes:
            continue
        first_at, first = row['labels'][model.TARGET]
        last = db.execute('''SELECT observed_at,payload FROM overnight_outcome
            WHERE prediction_id=? AND observed_at>? AND observed_at<? ORDER BY observed_at DESC LIMIT 1''',
            (row['reportId'], first_at, through.isoformat())).fetchone()
        if not last:
            continue
        try:
            snapshot = json.loads(last[1])
            values = [number(item.get('actualNetReturn')) for item in snapshot['targets']
                      if item.get('target') == model.TARGET]
            latest = values[0] if len(values) == 1 else None
        except (AttributeError, KeyError, TypeError, ValueError):
            latest = None
        if latest != first:
            changes[code] = {'first': first, 'firstAt': first_at, 'latest': latest, 'latestAt': last[0]}
    return changes


def attach(db, entry, live, through):
    key = entry['day'], entry['cutoff']
    study = entry['study']
    if 'selection' not in study:
        return
    if not model.matches(study, live, key):
        raise ValueError('Mismatch between stored selection and automatic window')
    value = study['selection']
    selected = value['rows']
    family, original = reference(db, key)
    if reference_matches(family, original, live):
        benchmark = tail_benchmark.inputs(study, original, live)
        sources = tail_benchmark.common_sources(live, selected)
        pairs = {str(k): plan(original, selected, k) for k in LIMITS}
        pairs['displayed'] = plan(original, selected, 3, shared=False)
    else:
        # Score the verified predictions, but never compare or simulate a truncated reference.
        original, benchmark, sources = [], {}, {}
        pairs = {kind: {'status': 'UNVERIFIED'} for kind in ('displayed', *map(str, LIMITS))}
    window = {
        'day': key[0], 'costBps': value['costBps'], 'family': family, 'pairs': pairs,
        'benchmark': benchmark, 'commonSources': sources, 'shared': len(original),
        'size': len(selected), 'names': {r['code']: r.get('name') for r in original},
        'records': [{**row, 'control': study['distribution']['targets'][model.TARGET]['control']} for row in selected]}
    calibration = study.get('tailCalibration')
    if original and calibration and tail_calibration.matches(calibration, key, live, value['costBps']):
        estimates = {r['code']: r for r in calibration['rows']}
        joint = {r['code']: r['expected'] for r in selected}
        control = study['distribution']['targets'][model.TARGET]['control']['expected']
        window['calibration'] = [{**estimates[r['code']], 'original': r['expected'],
                                  'joint': joint[r['code']], 'control': control} for r in original]
        if continuation_evidence.morning_matches(study, key, value['costBps']):
            morning = study['morningMove']
            forecasts = {(r['code'], r['reportId']): r for r in morning['rows']}
            window['morningId'] = morning['fingerprint']
            for item in window['calibration']:
                forecast = forecasts.get((item['code'], item['reportId']))
                if forecast:
                    item['morning'] = {**forecast, 'baseUp': morning['baseUp'], 'control': morning['control']}
        elif study.get('morningMove') or study.get('morningError'):
            window['morningError'] = True
        ordered = sorted(window['calibration'], key=lambda r: -r['expected'])
        pairs['calibration'] = plan(original, [{'code': r['code'], 'rank': round(-r['expected'], 8)}
                                               for r in ordered], 3)
    elif calibration or study.get('tailCalibrationError'):
        window['calibrationError'] = True
    join_outcomes(db, window, live, through)
    entry['selectionReview'] = window


def join_outcomes(db, window, live, through):
    """Apply first observations to a fixed plan, including a plan reopened from a replay archive."""
    outcomes = {r['code']: r['labels'][model.TARGET][1] for r in live
                if model.TARGET in r['labels'] and not r.get('actionKnownAt')}
    window['issues'] = {r['code']: missing_reason(db, r, window['day'], through)
                        for r in live if r['code'] not in outcomes}
    # read_panel only marks COVERED records spanning the exit date.
    window['uncheckedActions'] = sorted(r['code'] for r in live if r['code'] in outcomes and (
        not r.get('actionCoverageAt') or datetime.fromisoformat(r['actionCoverageAt']) >= through))
    window['revisions'] = settlement_changes(db, live, outcomes, through)
    if window.get('calibration'):
        by_code = {r['code']: r for r in live}
        for item in window['calibration']:
            row = by_code[item['code']]
            prices = row.get('entryPrices', {})
            item['actual'] = outcomes.get(item['code'])
            previous = item.get('actualOpen')
            item['actualOpen'] = None
            if (item['actual'] is not None and 'OPEN' in row['labels'] and prices.get('OPEN')
                    and prices['OPEN'] > 0 and prices['OPEN'] == prices.get(model.TARGET)):
                item['actualOpen'] = row['labels']['OPEN'][1]
            if previous is not None and item['actual'] is not None and previous != item['actualOpen']:
                raise ValueError('First published opening changed')
    for row in window['records']:
        code = row['code']
        if (row.get('actual') is not None and row['actual'] != outcomes.get(code)
                and window['issues'].get(code) != 'EX_DATE'):
            raise ValueError('First published settlement changed')
        row['actual'] = outcomes.get(code)
    for pair in window['pairs'].values():
        pair.pop('missing', None)
        pair.pop('metrics', None)
        if pair['status'] == 'PAIRED':
            pair['status'] = 'OPEN'
        settle(pair, outcomes)


def scores(windows):
    days = [[r for r in w['records'] if r['actual'] is not None] for w in windows]
    days = [day for day in days if day]
    info = {'days': len(days), 'samples': sum(map(len, days)), 'predictions': sum(len(w['records']) for w in windows)}
    info['missing'] = dict(Counter(reason for w in windows for reason in w.get('issues', {}).values()))
    if not days:
        return info

    def daily(fn):
        return fmean(fmean(fn(r) for r in day) for day in days)

    info.update(actual=daily(lambda r: r['actual'] > 0), actualLoss=daily(lambda r: r['actual'] <= LOSS_THRESHOLD))
    info['control'] = {
        'predicted': daily(lambda r: r['control']['profit']),
        'predictedLoss': daily(lambda r: r['control']['loss']),
        'profitBrier': daily(lambda r: (r['control']['profit'] - (r['actual'] > 0)) ** 2),
        'lossBrier': daily(lambda r: (r['control']['loss'] - (r['actual'] <= LOSS_THRESHOLD)) ** 2),
        'mae': daily(lambda r: abs(r['control']['expected'] - r['actual']))}
    for arm, profit, loss, net in [('distribution', 'profitSignal', 'rawLoss', 'rawExpected'),
                                   ('selected', 'profit', 'loss', 'expected')]:
        info[arm] = {'predicted': daily(lambda r: r[profit]), 'predictedLoss': daily(lambda r: r[loss]),
                     'profitBrier': daily(lambda r: (r[profit] - (r['actual'] > 0)) ** 2),
                     'lossBrier': daily(lambda r: (r[loss] - (r['actual'] <= LOSS_THRESHOLD)) ** 2),
                     'mae': daily(lambda r: abs(r[net] - r['actual']))}
    return info


def compare(pairs):
    info = {'paired': len(pairs)}
    if not pairs:
        return info
    for arm in ARMS:
        info[arm] = {m: fmean(p['metrics'][arm][m] for p in pairs) for m in ('profit', 'net', 'loss')}
    for field in ('profit', 'net'):
        gaps = [p['metrics']['selected'][field] - p['metrics']['original'][field] for p in pairs]
        info[field] = {'wins': sum(g > 1e-12 for g in gaps), 'ties': sum(abs(g) <= 1e-12 for g in gaps),
                       'withoutBest': fmean(sorted(gaps)[:-1]) if len(gaps) > 1 else None}
    return info


def action_review(windows):
    """Recheck settled prices with independent ex-date coverage. Never refill an incomplete top three."""
    days, dates, pairs = [], [], []
    for window in windows:
        unchecked = set(window['uncheckedActions'])
        rows = [r for r in window['records'] if r['actual'] is not None and r['code'] not in unchecked]
        days.append({'records': rows})
        verified = {r['code'] for r in rows}
        pair = window['pairs']['3']
        if pair['status'] == 'PAIRED' and all(pair['lists'][arm].keys() <= verified for arm in ARMS):
            dates.append(window['day'])
            pairs.append(pair)
    return {'dates': dates, 'top': compare(pairs), 'scores': scores(days)}


def revision_review(windows):
    """Hold the original picks fixed and use identical dates for both versions of the return."""
    first, latest, gaps = [], [], []
    leaders = missing = profit_flips = loss_flips = 0
    for window in windows:
        pair = window['pairs']['3']
        outcomes = {r['code']: r['actual'] for r in window['records'] if r['actual'] is not None}
        for code, revision in window['revisions'].items():
            before, after = revision['first'], revision['latest']
            if after is None:
                missing += 1
                outcomes.pop(code)
                continue
            outcomes[code] = after
            gaps.append(abs(after - before))
            profit_flips += (before > 0) != (after > 0)
            loss_flips += (before <= LOSS_THRESHOLD) != (after <= LOSS_THRESHOLD)
            if pair['status'] == 'PAIRED' and any(code in arm for arm in pair['lists'].values()):
                leaders += 1
        if pair['status'] == 'PAIRED':
            revised = {'status': 'OPEN', 'lists': pair['lists']}
            settle(revised, outcomes)
            if revised['status'] == 'PAIRED':
                first.append(pair)
                latest.append(revised)
    return {'changed': len(gaps), 'unavailable': missing, 'profitFlips': profit_flips, 'lossFlips': loss_flips,
            'maxChange': max(gaps, default=0), 'changedPicks': leaders,
            'first': compare(first), 'latest': compare(latest)}


def paired_summary(windows, kind):
    pairs = [w['pairs'][kind] for w in windows]
    info = compare([p for p in pairs if p['status'] == 'PAIRED'])
    info.update(windows=len(pairs), short=sum(p['status'] == 'SHORT' for p in pairs),
                unverified=sum(p['status'] == 'UNVERIFIED' for p in pairs),
                tied=sum(p['status'] == 'TIED' for p in pairs), pending=sum(p['status'] == 'OPEN' for p in pairs),
                includingTies=compare([p for p in pairs if 'metrics' in p]))
    return info


def segment(day, replay):
    if not replay:
        return 'FORWARD'
    if day < HOLDOUT_START:
        return 'DEVELOPMENT'
    if day <= HOLDOUT_END:
        return 'HOLDOUT'
    return 'LATER_REPLAY'


def account_checks(db, windows, cutoff, through):
    # Both lists were available before their settlement. Never choose simulation dates by missing outcomes.
    eligible = [w for w in windows if w['pairs']['3']['status'] in ('OPEN', 'PAIRED')]
    if not eligible:
        return []
    books = []
    for capital in (10000, 100000):
        for arm in ARMS:
            schedule = {w['day']: list(w['pairs']['3']['lists'][arm]) for w in eligible}
            book = simulate(db, schedule, cutoff, capital, through)
            if book:
                books.append({'arm': arm, **book})
    return books


def detail(window):
    pair = window['pairs']['3']
    row = {k: window[k] for k in ('day', 'family', 'shared', 'size')} | pair
    row['issues'] = window.get('issues', {})
    if window.get('calibration'):
        row['calibration'] = calibration_day(window)
    if 'uncheckedActions' in window:
        row['uncheckedActions'] = window['uncheckedActions']
    if window.get('revisions'):
        row['revisions'] = window['revisions']
    if not pair.get('lists'):
        return row
    original, selected = (pair['lists'][arm] for arm in ARMS)
    outcomes = {r['code']: r['actual'] for r in window['records']}
    picks = []
    for code in dict.fromkeys([*selected, *original]):
        change = selected.get(code, 0.) - original.get(code, 0.)
        net = outcomes.get(code)
        picks.append({'code': code, 'name': window['names'].get(code), 'net': net,
                      'difference': change * net if pair['status'] == 'PAIRED' else None})
    return {**row, 'picks': picks}


def calibration_day(window):
    """Inspect misses only after the original and calibrated lists have been frozen."""
    pair = window['pairs']['calibration']
    result = {'status': pair['status'], 'metrics': pair.get('metrics')}
    result.update(morning_summary([window]))
    if not pair.get('lists'):
        return result
    estimates = window['calibration']
    original = pair['lists']['original']
    misses = [r for r in estimates if r['code'] not in original and r['actual'] is not None and r['actual'] > 0]
    if misses:
        best = max(misses, key=lambda r: r['actual'])
        result['miss'] = {**best, 'name': window['names'].get(best['code']),
                          'originalRank': 1 + sum(r['original'] > best['original'] for r in estimates),
                          'inCalibrated': best['code'] in pair['lists']['selected']}
    return result


def morning_summary(windows):
    """Compare the very same stocks on both legs. Weight days equally for loss estimates."""
    errors = sum(bool(w.get('morningError')) for w in windows)
    eligible = [w for w in windows if w.get('calibration')]
    covered = [w for w in eligible if w.get('morningId')]
    if not covered and not errors:
        return {}
    days = []
    forecasts = unchecked = missing = 0
    for window in covered:
        matched = []
        for row in window['calibration']:
            if 'morning' not in row:
                continue
            forecasts += 1
            if row['actualOpen'] is None or row['actual'] is None:
                missing += 1
                continue
            if row['code'] in window.get('uncheckedActions', []):
                unchecked += 1
                continue
            move = row['actual'] - row['actualOpen']
            up = move > 0
            estimate = row['morning']
            probability, median = estimate['probability'], estimate['median']
            low, high = estimate['p10'], estimate['p90']
            control = estimate['control']
            matched.append({'up': up, 'called': probability > .5, 'correct': (probability > .5) == up,
                            'oldCorrect': (row['increment'] > 0) == up,
                            'mae': abs(move - median), 'oldMae': abs(move - row['increment']), 'flatMae': abs(move),
                            'brier': (probability - up) ** 2, 'baseBrier': (estimate['baseUp'] - up) ** 2,
                            'coverage': low <= move <= high, 'width': high - low,
                            'intervalScore': morning_move.interval_score(move, low, high),
                            'controlScore': morning_move.interval_score(move, control['p10'], control['p90']),
                            'totalMae': abs(row['opening'] + median - row['actual']),
                            'oldTotalMae': abs(row['expected'] - row['actual'])})
        if matched:
            days.append(matched)
    result = {'version': morning_move.VERSION, 'errors': errors, 'windows': len(eligible), 'covered': len(covered),
              'candidates': sum(len(w['calibration']) for w in eligible), 'forecasts': forecasts,
              'missing': missing, 'unchecked': unchecked, 'days': len(days), 'samples': sum(map(len, days))}
    if days:
        for field in ('correct', 'oldCorrect', 'called', 'up'):
            result[field] = sum(r[field] for rows in days for r in rows)
        for field in ('mae', 'oldMae', 'flatMae', 'brier', 'baseBrier', 'totalMae', 'oldTotalMae',
                      'coverage', 'width', 'intervalScore', 'controlScore'):
            result[field] = fmean(fmean(r[field] for r in rows) for rows in days)
        if len(days) > 1:
            gains = [fmean(r['oldMae'] - r['mae'] for r in rows) for rows in days]
            result['gainWithoutBest'] = fmean(sorted(gains)[:-1])
    return {'morning': result}


def calibration_summary(windows):
    available = [w for w in windows if w.get('calibration')]
    errors = sum(bool(w.get('calibrationError')) for w in windows)
    if not available and not errors:
        return {}
    days = [[r for r in w['calibration'] if r['actual'] is not None] for w in available]
    days = [rows for rows in days if rows]
    legs = [[r for r in rows if r['actualOpen'] is not None] for rows in days]
    legs = [rows for rows in legs if rows]
    result = {'version': tail_calibration.VERSION, 'errors': errors, 'days': len(days),
              'samples': sum(map(len, days)), 'legSamples': sum(map(len, legs)),
              'top': paired_summary(available, 'calibration')}
    result.update(morning_summary(available))
    if days:
        for field in ('original', 'joint', 'control', 'expected'):
            result[field] = fmean(fmean(abs(r[field] - r['actual']) for r in rows) for rows in days)
    if legs:
        result['opening'] = fmean(fmean(abs(r['opening'] - r['actualOpen']) for r in rows) for rows in legs)
        result['increment'] = fmean(fmean(abs(r['increment'] - (r['actual'] - r['actualOpen']))
                                         for r in rows) for rows in legs)
    return {'calibration': result}


def summarize(db, daily, through, replay):
    batches, latest, accounts = defaultdict(list), {}, []
    for entry in daily:
        window = entry.get('selectionReview')
        if not window:
            continue
        cutoff = entry['cutoff']
        latest[cutoff] = entry['study']['selection']
        batches[cutoff, window['costBps'], segment(entry['day'], replay)].append(window)
    groups = []
    for (cutoff, cost, phase), windows in batches.items():
        identity = {'cutoff': cutoff, 'costBps': cost, 'segment': phase}
        books = account_checks(db, windows, cutoff, through)
        accounts.extend({**identity, **book} for book in books)
        groups.append({**identity, 'start': windows[0]['day'], 'end': windows[-1]['day'],
                       **calibration_summary(windows),
                       'scores': scores(windows), 'top': paired_summary(windows, '3'),
                       'actionReview': action_review(windows), 'revisionReview': revision_review(windows),
                       'benchmark': tail_benchmark.summarize(windows),
                       'commonSources': tail_benchmark.summarize(windows, 'commonSources'),
                       'displayed': paired_summary(windows, 'displayed'),
                       'other': [{'k': k, **paired_summary(windows, str(k))} for k in LIMITS if k != 3],
                       'history': [detail(w) for w in windows],
                       'accounts': [{k: v for k, v in b.items() if k not in ('events', 'flags', 'curve')}
                                    for b in books]})
    result = {'version': model.VERSION, 'target': model.TARGET, 'groups': groups, 'latest': latest,
              'holdoutStart': HOLDOUT_START, 'holdoutEnd': HOLDOUT_END}
    if not replay:
        comparison = morning_pool.review(daily, db=db, through=through)
        if comparison:
            for pool in comparison:
                rank = morning_rank_review.review(daily, pool, through=through)
                if rank:
                    pool['pairwise'] = rank
                market = morning_market_review.review(db, daily, pool, through=through)
                if market:
                    pool['marketShift'] = market
            result['morningPoolByStock'] = comparison
    return result, accounts
