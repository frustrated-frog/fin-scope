"""Chronological shadow comparisons. Rank before joining outcomes, never promote a substitute."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import json
import logging
from statistics import fmean

from finscope_market_data.forecast.trading_calendar import next_session, previous_session
from finscope_market_data.overnight import (
    continuation, continuation_evidence, distribution_review, environment, environment_review, return_distribution,
    loss_guard, loss_review, morning_market_forward, morning_pool, morning_rank_forward,
    opening_review, opening_update, regime_model,
    regime_review, scan_path,
    staged_forecast,
    tail_calibration, tail_holdout, tail_selection, tail_selection_review,
)
from finscope_market_data.overnight.source_comparison import on_time
from finscope_market_data.overnight.v2_evidence import DIRECTION, FAMILIES, HISTORY_DAYS, observations, read_panel
from finscope_market_data.overnight.v2_execution import simulate
from finscope_market_data.overnight.v2_ranking import VERSION, study


logger = logging.getLogger(__name__)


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


def due_holdings(through):
    # A still-open target session must not displace the oldest complete day.
    cursor = through.date()
    if through.hour >= 15:
        cursor += timedelta(days=1)
    target = previous_session(cursor)
    for _ in range(5):
        signal = previous_session(target) if target else None
        if not signal:
            break
        yield str(signal), '15:00'
        target = signal


def recent_holdings(panel, through):
    """Keep due dates even when their settlements are late. A baseline is not a stock call."""
    days = []
    for day, cutoff in due_holdings(through):
        rows = panel.get((day, cutoff), [])
        target = next_session(date.fromisoformat(day))
        if not target or not rows:
            continue
        result = {'day': day, 'target': str(target), 'pending': 0, 'baseline': 0, 'exDate': 0,
                  'unchecked': 0, 'observations': []}
        for row in rows:
            label = row['labels'].get(DIRECTION)
            if row.get('priorOnly'):
                result['baseline'] += 1
            elif row.get('actionKnownAt'):
                result['exDate'] += 1
            elif not label or datetime.fromisoformat(label[0]) >= through:
                result['pending'] += 1
            else:
                result['unchecked'] += int(not row.get('actionCoverageAt'))
                result['observations'].append({'probability': row['up'], 'actualUp': bool(label[1])})
        days.append(result)
    return days


def direction_errors(rows, calibration):
    estimates = {(v['reportId'], v['code']): v for v in calibration}
    pairs = []
    for row in rows:
        estimate = estimates.get((row['reportId'], row['code']))
        if estimate is None or DIRECTION not in row['labels']:
            continue
        y = row['labels'][DIRECTION][1]
        a, b = row['up'], estimate['calibrated']
        watch = estimate.get('watch', b >= .5)
        pairs.append({'code': row['code'], 'fallback': estimate.get('fallback', False),
                      'originalUp': a >= .5, 'shadowUp': watch, 'fixedUp': b >= .5, 'original': (a - y)**2, 'shadow': (b - y)**2,
                      'originalHit': (a >= .5) == y, 'shadowHit': watch == y, 'actualUp': y})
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
    for name in ('original', 'fixed', 'shadow'):
        # A date with no positive outcomes (or no calls) has undefined recall (or precision).
        field = name + 'Up'
        summary[name + 'CallRate'] = daily_mean(field)
        for metric, subset, outcome in [('Recall', lambda r: r['actualUp'], field),
                                        ('FalsePositive', lambda r: not r['actualUp'], field),
                                        ('Precision', lambda r: r[field], 'actualUp')]:
            observed = [[r[outcome] for r in group if subset(r)] for group in days]
            values = [fmean(group) for group in observed if group]
            summary[name + metric] = fmean(values) if values else None
            summary[name + metric + 'Days'] = len(values)
    summary['recallDays'] = summary['originalRecallDays']
    additions = [r for group in days for r in group if r['shadowUp'] and not r['originalUp']]
    summary.update(added=len(additions), addedUp=sum(int(r['actualUp']) for r in additions))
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
        if 'morningRank' in value and not morning_rank_forward.timely(job, through):
            value.pop('morningRank')
            value['morningRankError'] = 'INVALID_WINDOW'
        if 'morningMarket' in value and not morning_market_forward.timely(job, through):
            value.pop('morningMarket')
            value['morningMarketError'] = 'INVALID_WINDOW'
        if (key[1] != scan_path.CUTOFF or job.get('mode') != 'TAIL_ENTRY'
                or not timely_stage(value, key, job['finishedAt'])):
            value.pop('scanPath', None)
        if not timely_stage(value, key, job['finishedAt']):
            value.pop('distribution', None)
            value.pop('selection', None)
            value.pop('tailCalibration', None)
            value.pop('morningMove', None)
            value.pop('morningPool', None)
            value.pop('morningPriceVersion', None)
            value.pop('lossGuard', None)
            value.pop('regime', None)
        staged = value.get('staged') or {}
        if staged.get('version') != staged_forecast.VERSION or not timely_stage(value, key, job['finishedAt']):
            value.pop('staged', None)
        extra = value.get('continuation') or {}
        if (not continuation_evidence.compatible(extra, key, value.get('costBps'))
                or not timely_stage(value, key, job['finishedAt'])):
            value.pop('continuation', None)
        context = value.get('environment')
        if not environment.valid(context, key, value.get('costBps')) or not timely_stage(value, key, job['finishedAt']):
            value.pop('environment', None)
        if job['mode'] == 'AFTER_CLOSE_HOLDING':
            combined = studies.setdefault(key, {'direction': {'rows': []}, 'targets': {}})
            if 'regime' in value:
                combined.setdefault('holdingRegimes', []).append(value['regime'])
            if value.get('regimeError'):
                combined['regimeError'] = value['regimeError']
            if 'distribution' in value:
                combined.setdefault('holdingDistributions', []).append(value['distribution'])
                if 'lossGuard' in value:
                    combined.setdefault('holdingLossGuards', []).append((value['lossGuard'], value['distribution']))
            if value.get('lossGuardError'):
                combined['lossGuardError'] = value['lossGuardError']
            combined['direction']['rows'].extend(value.get('direction', {}).get('rows', []))
            if 'environment' in value:
                group = combined.setdefault('environment', {**context, 'rows': []})
                if group['market'] == context['market'] and group['directionFit'] == context['directionFit']:
                    group['rows'].extend(context['rows'])
            if 'continuation' in value:
                group = combined.setdefault('continuation', {**extra, 'direction': {'rows': []}})
                if group['artifactId'] == extra['artifactId']:
                    group['direction']['rows'].extend(extra['direction']['rows'])
            if 'staged' in value:
                staged_group = combined.setdefault('staged', {'version': staged_forecast.VERSION, 'direction': {'rows': []}})
                staged_group['direction']['rows'].extend(staged['direction'].get('rows', []))
        else:
            studies[key] = value
    return studies


def rankings(target, estimates, staged, extra=None):
    variants = {'selected': estimates.get('rows', [])}
    if target == '10:00' and extra and extra.get('ranking'):
        variants['continuation'] = extra['ranking']
    if variants['selected'] and 'riskScore' in variants['selected'][0]:
        variants['risk'] = sorted(variants['selected'], key=lambda r: (-r['riskScore'], r['code']))
    stage_rows = staged.get('targets', {}).get(target, {}).get('rows', [])
    if stage_rows:
        variants['staged'] = stage_rows
        if target != 'OPEN' and len({row['opening'] for row in stage_rows}) > 1:
            variants['gap'] = sorted(stage_rows, key=lambda r: (-r['opening'], r['code']))
    return variants


def scan_comparison(entry, path, rows, plans):
    """Compare the two fitted arms and original estimates on the exact same windows, including fallbacks."""
    study = {}
    for method in (scan_path.METHOD, scan_path.CONTROL):
        predictions = path[method]['direction']['rows']
        study[method] = {'errors': direction_errors(rows, predictions),
                         'top': top_three_direction(rows, predictions)}
    entry['scanComparison'] = study
    paired_rankings(entry, rows, plans, scan_path.TARGET, 'scanBase',
                    {m: path[m]['ranking'] for m in (scan_path.METHOD, scan_path.CONTROL)})


def paired_rankings(entry, rows, plans, target, base_method, rankings):
    day, cutoff = entry['day'], entry['cutoff']
    method, control_method = rankings
    for k in (1, 3, 5):
        full, control = [pair(rows, ranking, target, k) for ranking in rankings.values()]
        if not full or not control or full['base'] != control['base']:
            continue
        if k == 3:
            plans[cutoff, base_method][day] = full['base']
            plans[cutoff, method][day] = full['selected']
            plans[cutoff, control_method][day] = control['selected']
        item = {'k': k, 'target': target, 'method': method,
                'base': full['base'], 'selected': full['selected'], 'control': control['selected']}
        missing = set(full.get('missing', [])) | set(control.get('missing', []))
        if missing:
            item['missing'] = sorted(missing)
        else:
            item.update(original=full['original'], shadow=full['shadow'], single=control['shadow'])
        entry['pairs'].append(item)


def scan_summary(daily):
    windows = [d for d in daily if d.get('scanComparison')]
    summary = {'version': scan_path.VERSION, 'windows': len(windows), 'groups': []}
    if not windows:
        return summary
    latest = windows[-1]['study']['scanPath']
    rows = [row for d in windows for row in d['study']['scanPath'][scan_path.METHOD]['direction']['rows']]
    reasons = Counter(r['reason'] for r in rows if r['fallback'])
    summary.update(start=windows[0]['day'], end=windows[-1]['day'], count=len(rows),
                   verified=len(rows) - sum(reasons.values()), reasons=dict(reasons),
                   mixedSources=sum(len(set(r['path']['sources'])) > 1 for r in rows if not r['fallback']),
                   directionFit=latest['directionFit'], rankFit=latest['rankFit'])
    same_source = [r['sameSource'] for r in rows if r.get('sameSource')]
    if same_source:
        summary['sameSourceCount'] = len(same_source)
    comparisons = [d['scanComparison'] for d in windows]
    for method in (scan_path.METHOD, scan_path.CONTROL):
        days = [c[method]['errors'] for c in comparisons if c[method]['errors']]
        picks = [c[method]['top'] for c in comparisons
                 if all(c[m]['top'] and 'selectedUp' in c[m]['top'] for m in (scan_path.METHOD, scan_path.CONTROL))]
        if days:
            summary[method] = direction_summary(scan_path.CUTOFF, days, picks)
    decisions = [r for c in comparisons for r in c[scan_path.METHOD]['errors']]
    dropped = [r for r in decisions if r['originalUp'] and not r['shadowUp']]
    summary.update(dropped=len(dropped), droppedUp=sum(int(r['actualUp']) for r in dropped))
    summary['groups'] = ranking_summary(windows, scan_path.METHOD)
    return summary


def ranking_summary(windows, method):
    groups = []
    for k in (1, 3, 5):
        matches = [p for d in windows for p in d['pairs'] if p['method'] == method and p['k'] == k]
        settled = [p for p in matches if 'shadow' in p]
        group = {'k': k, 'windows': len(matches), 'paired': len(settled)}
        if settled:
            gaps = [p['shadow'] - p['single'] for p in settled]
            group.update({field: fmean(p[field] for p in settled) for field in ('original', 'single', 'shadow')})
            gains = [p['shadow'] - p['original'] for p in settled]
            group.update(betterDays=sum(x > 0 for x in gaps),
                         changedDays=sum(set(p['selected']) != set(p['control']) for p in settled),
                         beatOriginal=sum(x > 0 for x in gains),
                         withoutBestOriginal=(sum(gains) - max(gains)) / (len(gains) - 1) if len(gains) > 1 else None,
                         withoutBest=(sum(gaps) - max(gaps)) / (len(gaps) - 1) if len(gaps) > 1 else None)
        groups.append(group)
    return groups


def environment_comparison(entry, context, rows, plans):
    cutoff = entry['cutoff']
    if not environment.valid(context, (entry['day'], cutoff), rows[0]['costBps']):
        return
    expected = {(r['code'], r['reportId']): r['up'] for r in rows}
    forecasts = context['rows']
    if cutoff == '15:00':
        forecasts = [r for r in forecasts if (r['code'], r['reportId']) in expected]
    if (len(forecasts) != len(expected)
            or {(r['code'], r['reportId']): r['original'] for r in forecasts} != expected):
        return
    if cutoff != '15:00':
        if not environment.ranking_matches(context, rows):
            return
        paired_rankings(entry, rows, plans, environment.TARGET, 'envBase',
                        {'envPool': context['ranking'], 'envIndustry': context['peerRanking']})
    errors = {}
    for field in ('marketUp', 'industryUp', 'calibrated'):
        predictions = [{**r, 'calibrated': r[field]} for r in forecasts]
        errors[field] = direction_errors(rows, predictions)
    entry['environmentErrors'] = errors
    entry['environmentOutcomes'] = environment_review.outcomes({**context, 'rows': forecasts}, rows, errors['calibrated'])


def environment_summary(daily):
    result = {}
    for cutoff in ('14:30', '14:45', '15:00'):
        windows = [w for w in daily if w['cutoff'] == cutoff and 'environmentOutcomes' in w]
        if not windows:
            continue
        info = environment_review.summary(windows)
        for field in ('marketUp', 'industryUp', 'calibrated'):
            days = [w['environmentErrors'][field] for w in windows if w['environmentErrors'][field]]
            if days:
                info[field] = direction_summary(cutoff, days, [])
        info['groups'] = ranking_summary(windows, 'envPool') if cutoff != '15:00' else []
        result[cutoff] = info
    return result


def evaluate(db, through, *, replay=False):
    stored = {} if replay else frozen(db, through)
    # Only replay fits on earlier days. Forward review consumes the already frozen windows.
    panel = {}
    if replay:
        panel = read_panel(db, through)
        staged_forecast.enrich(db, panel)
        scan_path.enrich(db, panel)
    elif stored:
        panel = read_panel(db, through, window_keys=stored.keys())
    daily, directions, books = [], [], []
    picks = defaultdict(list)
    audits = {}
    samples, errors, plans = defaultdict(list), defaultdict(list), defaultdict(dict)
    for (day, cutoff), rows in sorted(panel.items()):
        decision = datetime.fromisoformat(f'{day}T{cutoff}')
        if len({r['costBps'] for r in rows}) != 1:
            continue
        result = study(panel, decision, rows, rows[0]['costBps']) if replay else stored.get((day, cutoff))
        if not result:
            continue
        if replay and result.get('selectionError'):
            raise ValueError(f'Selection replay failed at {decision}: {result["selectionError"]}')
        if replay and result.get('tailCalibrationError'):
            raise ValueError(f'Calibration replay failed at {decision}: {result["tailCalibrationError"]}')
        if replay and result.get('environmentError'):
            raise ValueError(f'Environment replay failed at {decision}: {result["environmentError"]}')
        if replay and result.get('scanPathError'):
            raise ValueError(f'Scan path replay failed at {decision}: {result["scanPathError"]}')
        if replay and result.get('stagedError'):
            raise ValueError(f'Staged replay failed at {decision}: {result["stagedError"]}')
        if replay:
            extra = continuation_evidence.predict(db, decision, rows, rows[0]['costBps'], experiments=result)
            if result.get('morningError'):
                raise ValueError(f"Opening half-hour replay failed at {decision}: {result['morningError']}")
            if extra:
                result['continuation'] = extra
        extra = result.get('continuation') or {}
        if extra and not continuation_evidence.compatible(extra, (day, cutoff), rows[0]['costBps']):
            extra = {}
        if extra:
            first = audits.get(cutoff, {}).get('start', day)
            audits[cutoff] = {k: v for k, v in extra.items() if k not in ('direction', 'ranking')}
            audits[cutoff].update(start=first, end=day)
        entry = {'day': day, 'cutoff': cutoff, 'study': result, 'pairs': []}
        if replay and result.get('distributionError'):
            raise ValueError(f"Distribution replay failed at {decision}: {result['distributionError']}")
        try:
            tail_selection_review.attach(db, entry, rows, through)
        except Exception as error:
            if replay:
                raise
            logger.exception('Invalid frozen tail selection at %s', decision)
            entry['selectionError'] = type(error).__name__
        try:
            distribution_review.attach(entry, rows)
        except Exception as error:
            if replay:
                raise
            logger.exception('Invalid frozen distribution at %s', decision)
            entry['distributionError'] = type(error).__name__
        if replay and result.get('regimeError'):
            raise ValueError(f"Weekly model failed at {decision}: {result['regimeError']}")
        try:
            regime_review.attach(entry, rows)
        except Exception as error:
            if replay:
                raise
            logger.exception('Invalid weekly forecasts at %s', decision)
            entry['regimeError'] = type(error).__name__
        if replay and result.get('lossGuardError'):
            raise ValueError(f"Loss classifier failed at {decision}: {result['lossGuardError']}")
        try:
            loss_review.attach(entry)
            if replay and entry.get('lossGuardError'):
                raise ValueError(f"Loss evidence mismatch at {decision}")
        except Exception as error:
            if replay:
                raise
            logger.exception('Invalid loss estimates at %s', decision)
            entry['lossGuardError'] = type(error).__name__
        staged = result.get('staged') or {}
        for method, model in [('direction', result), ('stagedDirection', staged),
                              ('continuationDirection', extra)]:
            probabilities = model.get('direction', {}).get('rows', [])
            if method != 'direction' and cutoff != '15:00':
                selection = top_three_direction(rows, probabilities)
                if selection:
                    entry['topThreeDirection' if method == 'stagedDirection' else 'continuationTop'] = selection
                    picks[cutoff, method].append(selection)
            entry[method] = direction_errors(rows, probabilities)
            if entry[method]:
                errors[cutoff, method].append(entry[method])
        for target, estimates in result['targets'].items():
            for method, ranking in rankings(target, estimates, staged, extra).items():
                for k in (1, 3, 5):
                    item = pair(rows, ranking, target, k)
                    if item:
                        entry['pairs'].append({**item, 'method': method, 'target': target, 'k': k})
                        samples[cutoff, target, k, method].append(item)
                        if k == 3 and target == '10:00':
                            plans[cutoff, method][day] = item['selected']
                            base_method = 'base' if method == 'selected' else method + 'Base'
                            plans[cutoff, base_method][day] = item['base']
        path = result.get('scanPath')
        if scan_path.compatible(path, decision, rows, rows[0]['costBps']):
            scan_comparison(entry, path, rows, plans)
        environment_comparison(entry, result.get('environment'), rows, plans)
        daily.append(entry)
    staged_directions, continuation_directions = [], []
    for (cutoff, method), days in errors.items():
        series = {'direction': directions, 'stagedDirection': staged_directions,
                  'continuationDirection': continuation_directions}[method]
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
               'environmentVersion': environment.VERSION, 'environments': environment_summary(daily),
               'scanPath': scan_summary(daily),
               'groups': groups, 'directions': directions, 'stagedDirections': staged_directions,
               'stagedVersion': staged_forecast.VERSION, 'continuationVersion': continuation.VERSION,
               'continuationDirections': continuation_directions, 'continuationAudits': audits,
               'accounts': [{k: v for k, v in b.items() if k not in ('events', 'flags', 'curve')} for b in books]}
    report = {'summary': summary, 'windows': daily, 'accounts': books}
    if not replay:
        summary['recentHoldings'] = recent_holdings(panel, through)
    if any(w.get('selectionError') or w['study'].get('selectionError') for w in daily):
        summary['selectionError'] = 'INCOMPLETE'
    try:
        summary['selection'], report['selectionAccounts'] = tail_selection_review.summarize(db, daily, through, replay)
        if replay:
            tail_holdout.bind(summary['selection'], daily)
    except Exception as error:
        if replay:
            raise
        logger.exception('Could not summarize overnight tail selection')
        summary['selectionError'] = type(error).__name__
    if any('distributionError' in w or w['study'].get('distributionError') for w in daily):
        summary['distributionError'] = 'INCOMPLETE'
    try:
        summary['distribution'], report['distributionAccounts'] = distribution_review.summarize(db, daily, through)
    except Exception as error:
        if replay:
            raise
        logger.exception('Could not summarize overnight return distributions')
        summary['distributionError'] = type(error).__name__
    if any('regimeError' in w or w['study'].get('regimeError') for w in daily):
        summary['regimeError'] = 'INCOMPLETE'
    summary['regime'] = regime_review.summarize(daily)
    if any('lossGuardError' in w or w['study'].get('lossGuardError') for w in daily):
        summary['lossGuardError'] = 'INCOMPLETE'
    try:
        summary['lossGuard'], report['lossAccounts'] = loss_review.summarize(db, daily, through)
    except Exception as error:
        if replay:
            raise
        logger.exception('Could not summarize loss estimates')
        summary['lossGuardError'] = type(error).__name__
    return report


def selection_board(store, job, now):
    """Expose only verified on-time inputs. Replays stay out of jobs and forward performance."""
    study = job.get('shadowStudy') or {}
    key = job['signalDate'], job['cutoff']
    decision = datetime.fromisoformat('T'.join(key))
    if (job.get('mode') != 'TAIL_ENTRY' or key[1] not in tail_selection.CUTOFFS
            or job.get('phase') != 'PREDICT' or not on_time(job, decision)
            or datetime.fromisoformat(job['finishedAt']) > now or study.get('version') != VERSION
            or study.get('origin') != 'FORWARD' or not timely_stage(study, key, job['finishedAt'])):
        return None
    live = observations(job.get('candidates', []), job['results'], key[1])
    reference = (job.get('sourceStudy') or {}).get('targets', {}).get(tail_selection.TARGET)
    if reference and not tail_selection_review.reference_matches(reference.get('family'), reference['base'], live):
        raise ValueError('Unverified original board')
    if 'selection' in study:
        if not tail_selection.matches(study, live, key):
            raise ValueError('Invalid live selection')
        board = {'origin': 'FORWARD', 'computedAt': study['computedAt'], 'forecast': study['selection']}
        calibration = study.get('tailCalibration')
        if calibration and tail_calibration.matches(calibration, key, live, study['costBps']):
            board['calibration'] = calibration
            if continuation_evidence.morning_matches(study, key, study['costBps']):
                board['morning'] = study['morningMove']
                if morning_pool.matches(study):
                    board['morningPool'] = study['morningPool']
        return board
    if study.get('selectionError'):
        return None
    path = store.path.parent / 'overnight-v2' / 'summary.json'
    if not path.is_file():
        return None
    replay = json.loads(path.read_bytes())
    summary = replay.get('selection') or {}
    if (replay.get('version') != VERSION or replay.get('origin') != 'REPLAY'
            or summary.get('version') != tail_selection.VERSION or replay.get('selectionError')
            or not datetime.fromisoformat(job['finishedAt']) < datetime.fromisoformat(replay['through']) <= now):
        return None
    value = summary.get('latest', {}).get(key[1])
    if not tail_selection.matches({**study, 'selection': value}, live, key):
        return None
    return {'origin': 'REPLAY', 'computedAt': replay['through'], 'forecast': value}


def dashboard(store, now):
    with store.connect() as db:
        db.execute('BEGIN')
        result = {'forward': evaluate(db, now)['summary']}
        try:
            result['opening'] = opening_review.report(db, now)
        except Exception as error:
            logger.exception('Could not verify frozen opening quotes')
            result['openingError'] = type(error).__name__
    opening_path = store.path.parent / 'overnight-opening' / 'summary.json'
    if opening_path.is_file():
        try:
            opening = json.loads(opening_path.read_bytes())
            if (opening['version'] == opening_update.VERSION and opening['origin'] == 'REPLAY'
                    and datetime.fromisoformat(opening['through']) <= now):
                result['openingReplay'] = opening
        except (OSError, KeyError, TypeError, ValueError) as error:
            logger.exception('Could not read opening replay')
            result['openingReplayError'] = type(error).__name__
    path = store.path.parent / 'overnight-v2' / 'summary.json'
    if path.is_file():
        replay = json.loads(path.read_bytes())
        if (replay.get('version') == VERSION and replay.get('origin') == 'REPLAY'
                and replay.get('stagedVersion', staged_forecast.VERSION) == staged_forecast.VERSION):
            if (replay.get('distribution') or {}).get('version') != return_distribution.VERSION:
                replay.pop('distribution', None)
            if not replay.get('distribution') or (replay.get('selection') or {}).get('version') != tail_selection.VERSION:
                replay.pop('selection', None)
            elif not replay.get('selectionError'):
                try:
                    tail_holdout.refresh(store, path.parent, replay, now)
                except Exception as error:
                    logger.exception('Could not recheck the frozen overnight holdout')
                    replay['selection']['refreshError'] = type(error).__name__
            if not replay.get('distribution') or (replay.get('lossGuard') or {}).get('version') != loss_guard.VERSION:
                replay.pop('lossGuard', None)
            if (replay.get('regime') or {}).get('version') != regime_model.VERSION:
                replay.pop('regime', None)
            if replay.get('environmentVersion') != environment.VERSION:
                replay.pop('environmentVersion', None)
                replay.pop('environments', None)
                replay['accounts'] = [a for a in replay.get('accounts', []) if not a['method'].startswith('env')]
            if (replay.get('scanPath') or {}).get('version') != scan_path.VERSION:
                replay.pop('scanPath', None)
                replay['accounts'] = [a for a in replay.get('accounts', []) if not a['method'].startswith('scan')]
            if replay.get('continuationVersion') != continuation.VERSION:
                replay.pop('continuationDirections', None)
                replay.pop('continuationAudits', None)
                for field in ('accounts', 'groups'):
                    replay[field] = [row for row in replay.get(field, []) if not row['method'].startswith('continuation')]
            result['replay'] = replay
    return result
