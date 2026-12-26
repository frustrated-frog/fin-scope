"""Score the 09:35 update on first-published 10:00 prices. Never mix replay with live rows."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from statistics import fmean

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_activity, opening_ceiling, opening_direction, opening_extremes
from finscope_market_data.overnight import opening_activity_shift, opening_liquidity
from finscope_market_data.overnight import opening_location_forward as location
from finscope_market_data.overnight import opening_resolution, opening_shape, opening_update as model
from finscope_market_data.overnight import opening_flat, opening_flat_history, opening_gap, opening_marks
from finscope_market_data.overnight import opening_persistence, opening_quota
from finscope_market_data.overnight import opening_window as window
from finscope_market_data.overnight import v2_evidence
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.tail_selection import TARGET

# Shadow forecasts never participate in live model selection.
DIRECTION_FIELDS = (*opening_direction.FIELDS, opening_resolution.FIELD, opening_flat_history.FIELD,
                    opening_activity_shift.FIELD)

# One definition per paired comparison, shared by per-list and deduplicated reports.
COMPARISONS = {
    opening_direction.ACTIVITY: ('activity', opening_activity.VERSION, opening_direction.COHORT),
    opening_direction.TYPICAL: ('typical', opening_activity.TYPICAL_VERSION, opening_direction.COHORT),
    opening_direction.BALANCED: ('balanced', opening_direction.BALANCED_VERSION, opening_direction.COHORT),
    opening_direction.CONFIRMED: ('confirmed', opening_direction.CONFIRMED_VERSION, opening_direction.BALANCED),
    opening_direction.FUSED: ('fused', opening_direction.FUSED_VERSION, opening_direction.CONFIRMED),
    opening_direction.REBOUND: ('rebound', opening_direction.REBOUND_VERSION, opening_direction.FUSED),
    opening_direction.PERSISTENCE: ('persistence', opening_persistence.VERSION, opening_direction.REBOUND),
    opening_direction.GAP: ('gap', opening_gap.VERSION, opening_direction.PERSISTENCE),
    opening_direction.FLAT: ('flat', opening_flat.VERSION, opening_direction.GAP),
    model.BLEND: ('moveBlend', model.BLEND_VERSION, opening_direction.BASE),
    opening_ceiling.FIELD: ('ceilingBlend', opening_ceiling.VERSION, model.BLEND),
    opening_resolution.FIELD: ('resolution', opening_resolution.VERSION, opening_direction.BASE),
    opening_flat_history.FIELD: ('flatHistory', opening_flat_history.VERSION, opening_resolution.FIELD),
    opening_activity_shift.FIELD: ('activityShift', opening_activity_shift.VERSION, opening_flat_history.FIELD),
}


def replay_quotes(db, plan):
    """Unversioned historical bars do not establish that a provider responded on time."""
    day = plan['day']
    quotes = {}
    for code in window.codes(plan['groups']):
        bar = model.archived_open(db, code, day)
        if bar:
            quotes[code] = {'source': 'ARCHIVED_5M', 'bar': bar.model_dump(mode='json'),
                            **window.forecast(plan, code, bar)}
    return quotes


def evaluate_row(db, day, cost, candidate, quote, through):
    row = {**candidate, 'status': 'NO_QUOTE'}
    if not quote:
        return row
    bar = quote['bar']
    row.update({k: quote[k] for k in (*DIRECTION_FIELDS, opening_shape.SCORE) if k in quote})
    if 'strongProbability' in quote:
        row.update({k: quote[k] for k in opening_extremes.FIELDS})
    row.update(source=quote['source'], frozenAt=quote.get('frozenAt'), open=bar['open'], close=bar['close'],
               first=bar['close'] / bar['open'] - 1, probability=quote['probability'], expectedMove=quote['expected'],
               p10=quote['p10'], p90=quote['p90'], status='PENDING')
    row = settle(db, day, cost, row, through)
    if row['status'] == 'SETTLED':
        row['updatedNet'] = row['close'] * (1 + row['expectedMove']) / row['entry'] - 1 - cost / 10000
    return row


def settle(db, day, cost, row, through):
    if through <= datetime.fromisoformat(f'{day}T{TARGET}'):
        return row
    prices = {}
    labels = v2_evidence.first_labels(db, {'id': row['reportId'], 'targetDate': day}, through, entry_prices=prices)
    if TARGET not in labels or not prices.get(TARGET) or prices[TARGET] <= 0:
        return {**row, 'status': 'MISSING_EXIT'}
    action, _ = v2_evidence.exit_action(db, row['code'], day, through)
    if action == 'EX_DATE':
        return {**row, 'status': 'EX_DATE'}
    stamp, net = labels[TARGET]
    entry = prices[TARGET]
    # Entry and cost are used only at settlement. The residual target is a raw price ratio.
    exit_price = window.exit_price(entry, net, cost)
    if exit_price <= 0:
        return {**row, 'status': 'MISSING_EXIT'}
    actual = round(exit_price / row['close'] - 1, 12)
    return {**row, 'status': 'SETTLED', 'verified': action == 'VERIFIED', 'observedAt': stamp, 'entry': entry,
            'actualMove': actual, 'actualNet': net}


def accuracy(windows):
    """Paired decisions only. Every stock, including explicit fallbacks, keeps its original weight."""
    result = paired_accuracy(windows, opening_direction.ACTIVITY)
    if result:
        for field, (name, _, _) in COMPARISONS.items():
            if field == opening_direction.ACTIVITY:
                continue
            comparison = paired_accuracy(windows, field)
            if comparison:
                result[name + 'Comparison'] = comparison
    return result


def by_stock(windows, field):
    """Count a stock once per day and cost. Keep the sole settled copy, reject conflicting copies."""
    paired = defaultdict(list)
    name, _, reference = COMPARISONS[field]
    fallback = name + 'Fallback'
    keys = ('close', 'actualMove', 'verified', fallback, opening_direction.ACTIVITY, reference, field)
    for batch in windows:
        for row in batch['rows']:
            if row['status'] == 'SETTLED' and all(k in row for k in keys):
                paired[batch['costBps'], batch['day'], row['code']].append(row)
    groups = []
    for cost in sorted({key[0] for key in paired}):
        days = defaultdict(list)
        conflicts, duplicates = 0, 0
        for (fee, day, _), copies in paired.items():
            if fee != cost:
                continue
            if any(any(row[k] != copies[0][k] for k in keys) for row in copies[1:]):
                conflicts += 1
                continue
            duplicates += len(copies) - 1
            days[day].append(copies[0])
        summary = paired_accuracy([{'rows': batch} for batch in days.values()], field)
        groups.append({'costBps': cost, 'conflicts': conflicts, 'duplicates': duplicates, 'comparison': summary})
    return groups


def _quota_row(copies):
    """Use the sole consistent exit even when it came from the second cutoff."""
    first = copies[0][1]
    fields = ('code', 'probability', opening_activity_shift.FIELD, *opening_liquidity.DECISIONS)
    row = {key: first[key] for key in fields}
    row.update(name=first.get('name'), cutoffs=sorted(cutoff for cutoff, _ in copies))
    settled = {(r['actualMove'], r['verified']) for _, r in copies if r['status'] == 'SETTLED'}
    if len(settled) == 1:
        move, verified = settled.pop()
        row.update(status='SETTLED', actualMove=move, verified=verified)
    elif settled:
        row['status'] = 'CONFLICT'
    else:
        statuses = {r['status'] for _, r in copies}
        row['status'] = next(key for key in ('EX_DATE', 'PENDING', 'MISSING_EXIT') if key in statuses)
    return row


def activity_quota_by_stock(windows):
    """Keep the reserved slot even when the two cutoffs disagree about the realized return."""
    pooled = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for batch in windows:
        for row in batch['rows']:
            if opening_liquidity.ROTATED in row:
                pooled[batch['costBps']][batch['day']][row['code']].append((batch['cutoff'], row))
    results = []
    for fee, by_day in sorted(pooled.items()):
        batches, days = [], []
        duplicates = conflicts = 0
        for day, by_code in sorted(by_day.items(), reverse=True):
            rows = [_quota_row(copies) for copies in by_code.values()]
            duplicates += sum(len(row['cutoffs']) - 1 for row in rows)
            conflicts += sum(row['status'] == 'CONFLICT' for row in rows)
            batches.append((day, rows))
            summary = opening_liquidity.compare_frozen(
                [(day, rows)], target='actualMove', primary='probability', activity=opening_activity_shift.FIELD)
            days.append(dict(day=day, comparison=summary, rows=rows))
        result = opening_liquidity.compare_frozen(
            batches, target='actualMove', primary='probability', activity=opening_activity_shift.FIELD)
        results.append(dict(costBps=fee, duplicates=duplicates, conflicts=conflicts, comparison=result, days=days))
    return results


def paired_accuracy(windows, field):
    name, version, previous = COMPARISONS[field]
    required = {opening_direction.ACTIVITY, previous, field}
    batches = [[r for r in w['rows'] if required.issubset(r)] for w in windows]
    quotes = [r for batch in batches for r in batch]
    if not quotes:
        return None
    settled = [[r for r in batch if r['status'] == 'SETTLED'] for batch in batches]
    days = [batch for batch in settled if batch]
    scored = [r for batch in days for r in batch]
    verified = [r for r in scored if r['verified']]

    def correct(row, key):
        return (row[key] > .5) == (row['actualMove'] > 0)

    def score(key):
        return {'correct': sum(correct(r, key) for r in scored),
                'verifiedCorrect': sum(correct(r, key) for r in verified),
                'hits': sum(r[key] > .5 and r['actualMove'] > 0 for r in scored),
                'misses': sum(r[key] <= .5 and r['actualMove'] > 0 for r in scored),
                'falseAlarms': sum(r[key] > .5 and r['actualMove'] <= 0 for r in scored),
                'dailyAccuracy': fmean(fmean(correct(r, key) for r in batch) for batch in days) if days else None,
                'brier': fmean(fmean((r[key] - (r['actualMove'] > 0)) ** 2 for r in batch)
                               for batch in days) if days else None}

    gains = [sum(correct(r, field) - correct(r, previous) for r in batch) for batch in days]
    result = {'version': version,
              'days': len(days), 'quotes': len(quotes), 'samples': len(scored),
              'verified': len(verified), 'fallbacks': sum(r[name + 'Fallback'] for r in scored),
              'allDownCorrect': sum(r['actualMove'] <= 0 for r in scored),
              'improvedDays': sum(g > 0 for g in gains), 'worseDays': sum(g < 0 for g in gains),
              'gainWithoutBest': sum(gains) - max(gains) if len(gains) > 1 else None,
              'previous': score(previous), 'activity': score(opening_direction.ACTIVITY)}
    if field != opening_direction.ACTIVITY:
        result[name] = score(field)
    if field in (opening_direction.CONFIRMED, opening_direction.FUSED, opening_direction.FLAT):
        result['previousField'] = previous
        result['blockedFalseAlarms'] = result['previous']['falseAlarms'] - result[name]['falseAlarms']
        result['lostHits'] = result['previous']['hits'] - result[name]['hits']
    if field in (opening_direction.FLAT, model.BLEND, opening_ceiling.FIELD, opening_resolution.FIELD,
                 opening_flat_history.FIELD, opening_activity_shift.FIELD):
        same = [opening_flat.same_count_correct((r['code'], r[previous], r[field], r['actualMove'] > 0)
                                                  for r in batch) for batch in days]
        extra = [sum(correct(r, field) for r in batch) - n for batch, n in zip(days, same)]
        result.update(sameCountCorrect=sum(same),
                      withoutBestVsSameCount=sum(extra) - max(extra) if len(extra) > 1 else None)
    if field in (model.BLEND, opening_ceiling.FIELD, opening_resolution.FIELD, opening_flat_history.FIELD,
                 opening_activity_shift.FIELD):
        changes = opening_activity_shift.changes(scored, previous, field, 'actualMove')
        result.update(previousField=previous, recoveredHits=changes['recovered'], lostHits=changes['missed'],
                      addedFalseAlarms=changes['falseAlarms'], blockedFalseAlarms=changes['avoided'])
    if field in (opening_direction.FLAT, opening_flat_history.FIELD):
        removed = [r for r in scored if r[field] <= .5 < r[previous]]
        result.update(blockedFlat=sum(r['actualMove'] == 0 for r in removed),
                      blockedDrops=sum(r['actualMove'] <= -opening_extremes.MOVE for r in removed),
                      lostStrong=sum(r['actualMove'] >= opening_extremes.MOVE for r in removed))
    if field in (opening_direction.REBOUND, opening_direction.PERSISTENCE, opening_direction.GAP):
        raised = [r for r in scored if r[previous] <= .5 < r[field]]
        result['raisedProbabilities'] = sum(r[previous] < r[field] for r in scored)
        result.update(previousField=previous, recoveredHits=sum(r['actualMove'] > 0 for r in raised),
                      addedFalseAlarms=sum(r['actualMove'] <= 0 for r in raised),
                      recoveredStrong=sum(r['actualMove'] >= opening_extremes.MOVE for r in raised),
                      addedDrops=sum(r['actualMove'] <= -opening_extremes.MOVE for r in raised))
    return result


def compare_direction(windows):
    # Counts are per stock. Score probabilities with equal day weight on paired settlements only.
    quotes = [r for w in windows for r in w['rows'] if 'cohortProbability' in r]
    if not quotes:
        return None
    daily = [[r for r in w['rows'] if 'cohortProbability' in r and r['status'] == 'SETTLED'] for w in windows]
    days = [batch for batch in daily if batch]
    paired = [r for batch in days for r in batch]
    up = [r for r in paired if r['actualMove'] > 0]
    verified = [r for r in paired if r['verified']]

    def score(field, rank):
        hits = sum(r[field] > .5 for r in up)
        alarms = sum(r[field] > .5 and r['actualMove'] <= 0 for r in paired)
        selected = [r for r in paired if rank in r]
        return {'hits': hits, 'missed': len(up) - hits, 'falseAlarms': alarms,
                'strongHits': sum(r[field] > .5 and r['actualMove'] >= opening_extremes.MOVE for r in up),
                'correct': hits + len(paired) - len(up) - alarms,
                'verifiedCorrect': sum((r[field] > .5) == (r['actualMove'] > 0) for r in verified),
                'brier': fmean(fmean((r[field] - (r['actualMove'] > 0)) ** 2 for r in batch)
                               for batch in days) if days else None,
                'selected': sum(rank in r for r in quotes), 'settled': len(selected),
                'winners': sum(r['actualMove'] > 0 for r in selected),
                'strong': sum(r['actualMove'] >= opening_extremes.MOVE for r in selected),
                'drops': sum(r['actualMove'] <= -opening_extremes.MOVE for r in selected)}

    return {'version': opening_direction.VERSION, 'quotes': len(quotes), 'days': len(days),
            'samples': len(paired), 'verified': len(verified), 'up': len(up),
            'strong': sum(r['actualMove'] >= opening_extremes.MOVE for r in up),
            'recovered': sum(r['probability'] <= .5 < r['cohortProbability'] for r in up),
            'lost': sum(r['cohortProbability'] <= .5 < r['probability'] for r in up),
            'base': score('probability', 'baseRank'), 'cohort': score('cohortProbability', 'cohortRank')}


def metrics(rows):
    scored = [r for r in rows if r['status'] == 'SETTLED']
    result = {'candidates': len(rows), 'quotes': sum('close' in r for r in rows), 'samples': len(scored),
              'unchecked': sum(not r['verified'] for r in scored)}
    if not scored:
        return result
    result.update(correct=sum((r['probability'] > .5) == (r['actualMove'] > 0) for r in scored),
                  up=sum(r['actualMove'] > 0 for r in scored), called=sum(r['probability'] > .5 for r in scored),
                  brier=fmean((r['probability'] - (r['actualMove'] > 0)) ** 2 for r in scored),
                  coverage=fmean(r['p10'] <= r['actualMove'] <= r['p90'] for r in scored),
                  mae=fmean(abs(r['expectedMove'] - r['actualMove']) for r in scored),
                  flatMae=fmean(abs(r['actualMove']) for r in scored),
                  tailMae=fmean(abs(r['expected'] - r['actualNet']) for r in scored),
                  updatedMae=fmean(abs(r['updatedNet'] - r['actualNet']) for r in scored))
    return result


def summarize(windows):
    days = [w for w in windows if w['samples']]
    result = {'days': len(days), **{k: sum(w[k] for w in windows)
                                    for k in ('candidates', 'quotes', 'samples', 'unchecked')}}
    if days:
        for field in ('correct', 'up', 'called'):
            result[field] = sum(w[field] for w in days)
        for field in ('brier', 'coverage', 'mae', 'flatMae', 'tailMae', 'updatedMae'):
            result[field] = fmean(w[field] for w in days)
        if len(days) > 1:
            result['gainWithoutBest'] = fmean(sorted(w['flatMae'] - w['mae'] for w in days)[:-1])
    return result


def sessions(through, count, replay):
    cursor = through.date()
    if through.strftime('%H:%M') >= (TARGET if replay else model.START):
        cursor += timedelta(days=1)
    for _ in range(count):
        cursor = previous_session(cursor)
        if not cursor or not previous_session(cursor):
            break
        yield str(cursor)


def price_direction(db, day, quotes, through, settled, marks):
    for code, quote in quotes.items():
        row = {'day': day, 'code': code, 'tradeLabel': code in settled, 'status': 'NO_MARK'}
        try:
            mark = window.read(db, opening_marks.key(day, code))
            if mark is not None and datetime.fromisoformat(mark['frozenAt']) >= through:
                mark = None
        except (KeyError, TypeError, ValueError):
            yield {**row, 'status': 'INVALID_MARK'}
            continue
        if mark is None:
            yield row
            continue
        if not opening_marks.verified(mark, quote, day, through):
            yield {**row, 'status': 'INVALID_MARK'}
            continue
        marks[code] = mark
        action, _ = v2_evidence.exit_action(db, code, day, through)
        if action == 'EX_DATE':
            yield {**row, 'status': 'EX_DATE'}
            continue
        bar, start = mark['bar'], quote['bar']['close']
        yield {**row, 'status': 'PRICED', 'verified': action == 'VERIFIED', 'start': start,
               'end': bar['close'], 'up': bar['close'] > start, 'onePrice': bar['high'] == bar['low'],
               'source': mark['source'], 'frozenAt': mark['frozenAt'],
               **{k: quote[k] for k in ('probability', *DIRECTION_FIELDS) if k in quote}}


def report(db, through, *, replay=False, count=5, archive=None):
    windows, skipped, prices = [], [], []
    studies = []
    for day in sessions(through, count, replay):
        plan = window.prepare(db, day) if replay else window.read(db, window.plan_key(day))
        if not plan:
            skipped.append({'day': day, 'reason': 'NOT_FROZEN'})
            continue
        if not replay:
            priors = opening_direction.HorizonInputs()
            groups = window.cohorts(db, day, priors=priors)
            if not window.valid_plan(plan, day, through) or not window.sources_match(plan, groups, priors):
                skipped.append({'day': day, 'reason': 'UNVERIFIED'})
                continue
        if not plan['model']:
            skipped.append({'day': day, 'reason': 'SHORT' if plan['groups'] else 'NO_TAIL'})
            continue
        quotes = {}
        if replay:
            quotes = replay_quotes(db, plan)
        else:
            for code in window.codes(plan['groups']):
                record = window.read(db, window.quote_key(day, code))
                if record and window.verified_quote(plan, code, record, through):
                    quotes[code] = record
        closed = through >= window.bounds(day)[1]
        orders = opening_liquidity.pooled(plan['groups'], quotes) if closed and not replay else {}
        sealed_location = None
        if orders:
            try:
                study = window.read(db, location.key(day))
            except json.JSONDecodeError:
                study = None
            if study and location.verified(study, plan, quotes, through):
                sealed_location = study
                studies.append(study)
        settled, marks, today = set(), {}, []
        for cutoff, group in plan['groups'].items():
            rows = [evaluate_row(db, day, group['costBps'], r, quotes.get(r['code']), through) for r in group['rows']]
            settled.update(r['code'] for r in rows if r['status'] == 'SETTLED')
            for row in rows:
                if decision := orders.get(group['costBps'], {}).get(row['code']):
                    row.update(decision)
                if model.BLEND in row:
                    row['moveBlendFallback'] = False
                if opening_ceiling.FIELD in row:
                    row['ceilingBlendFallback'] = row['code'] not in plan['activityModel']['ceiling']['references']
                if opening_resolution.FIELD in row:
                    opening = MinuteBar.model_validate(quotes[row['code']]['bar'])
                    row['resolutionFallback'] = opening_shape.SCORE not in row or opening_flat.price_mass(opening) is None
                    if opening_flat_history.FIELD in row:
                        check = window.history_check(plan['activityModel'], row['code'], opening,
                                                     row[opening_resolution.FIELD])
                        row.update({k: v for k, v in check.items() if k != opening_flat_history.FIELD})
                        if opening_activity_shift.FIELD in row:
                            row['activityShiftFallback'] = (
                                row[opening_activity_shift.FIELD] == row[opening_flat_history.FIELD])
                if 'activityProbability' in row:
                    row['activityFallback'] = row['code'] not in plan['activityModel']['references']
                if opening_direction.TYPICAL in row:
                    row['typicalFallback'] = row['code'] not in plan['activityModel']['typical']['references']
                if opening_direction.BALANCED in row:
                    row['balancedFallback'] = row['code'] not in plan['cohortModel']['balance']['references']
                if opening_direction.CONFIRMED in row:
                    row['confirmedFallback'] = row['code'] not in plan['cohortModel']['confirmation']['references']
                if opening_direction.FUSED in row:
                    row['fusedFallback'] = row['code'] not in plan['cohortModel']['fusion']['paired']
                if opening_direction.REBOUND in row:
                    rebound = plan['cohortModel']['rebound']
                    bar = MinuteBar.model_validate(quotes[row['code']]['bar'])
                    row['reboundFallback'] = opening_direction.rebound_input(rebound, bar) is None
                if opening_direction.PERSISTENCE in row:
                    row['persistenceFallback'] = row['code'] not in plan['cohortModel']['persistence']['references']
                if opening_direction.GAP in row:
                    row['gapFallback'] = row['code'] not in plan['cohortModel']['gap']['references']
                if opening_direction.FLAT in row:
                    bar = MinuteBar.model_validate(quotes[row['code']]['bar'])
                    row['flatFallback'] = opening_flat.flat_risk(plan['cohortModel']['flat'], bar) is None
            selection = plan.get('directionSelection')
            level_only = (plan['model']['probabilityFit'][0] == 0
                          and (not selection or selection['field'] == opening_direction.BASE))
            quota = None
            shift_quota = None
            if closed:
                opening_direction.rank(rows, level_only=level_only)
                opening_shape.rank(rows)
                opening_extremes.mark(rows)
                quota = opening_quota.review(rows, base=opening_resolution.FIELD, trial=opening_flat_history.FIELD)
                shift_quota = opening_quota.review(
                    rows, base=opening_flat_history.FIELD, trial=opening_activity_shift.FIELD)
            today.append({'day': day, 'cutoff': cutoff, 'signalDate': group['signalDate'], 'family': group['family'],
                          'costBps': group['costBps'], 'trainingThrough': plan['model']['through'],
                          'directionSelection': selection, 'levelOnly': level_only, 'rankingClosed': closed,
                          **({'flatHistoryQuota': quota} if quota else {}),
                          **({'activityShiftQuota': shift_quota} if shift_quota else {}),
                          'rows': rows, **metrics(rows)})
        if not replay and plan.get('priceMarkVersion') and through > opening_marks.bounds(day)[0]:
            daily = {r['code']: r for r in price_direction(db, day, quotes, through, settled, marks)}
            prices.extend(daily.values())
            for item in today:
                check = opening_marks.list_check(item['rows'], daily, (
                    'probability', model.BLEND, opening_ceiling.FIELD, opening_resolution.FIELD,
                    opening_flat_history.FIELD, opening_activity_shift.FIELD))
                if check:
                    item['priceCheck'] = check
        windows.extend(today)
        if archive is not None:
            archive.append({'plan': plan, 'quotes': quotes, 'priceMarks': marks,
                            **({'locationStudy': sealed_location} if sealed_location else {})})
    groups = []
    for cutoff, cost in sorted({(w['cutoff'], w['costBps']) for w in windows}):
        same = [w for w in windows if w['cutoff'] == cutoff and w['costBps'] == cost]
        group = {'cutoff': cutoff, 'costBps': cost, 'windows': same, **summarize(same)}
        comparison = compare_direction(same)
        if comparison:
            group['direction'] = comparison
        shape = opening_shape.compare(same)
        if shape:
            group['shapeRanking'] = shape
        paired = accuracy(same)
        if paired:
            group['accuracy'] = paired
        extremes = opening_extremes.compare(same)
        if extremes:
            group['extremes'] = extremes
        groups.append(group)
    shifted = by_stock(windows, opening_activity_shift.FIELD)
    ranked = activity_quota_by_stock(windows)
    locations = location.by_stock(studies, ranked) if studies else []
    return {'version': model.VERSION, 'origin': 'REPLAY' if replay else 'FORWARD',
            'through': through.isoformat(), 'groups': groups, 'skipped': skipped,
            'priceDirection': opening_marks.summarize(prices, ('probability', *DIRECTION_FIELDS))
            if prices else None,
            'moveBlendByStock': by_stock(windows, model.BLEND),
            'ceilingBlendByStock': by_stock(windows, opening_ceiling.FIELD),
            'resolutionByStock': by_stock(windows, opening_resolution.FIELD),
            'flatHistoryByStock': by_stock(windows, opening_flat_history.FIELD),
            **({'activityShiftByStock': shifted} if shifted else {}),
            **({'activityQuotaByStock': ranked} if ranked else {}),
            **({'openingLocationByStock': locations} if locations else {}),
            'shapeByStock': opening_shape.by_stock(windows),
            'fusedByStock': by_stock(windows, opening_direction.FUSED),
            'reboundByStock': by_stock(windows, opening_direction.REBOUND),
            'persistenceByStock': by_stock(windows, opening_direction.PERSISTENCE),
            'gapByStock': by_stock(windows, opening_direction.GAP),
            'flatByStock': by_stock(windows, opening_direction.FLAT)}
