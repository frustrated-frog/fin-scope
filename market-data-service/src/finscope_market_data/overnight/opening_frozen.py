"""Compare decisions on the same sealed first bars without rewriting historical scores."""
from collections import defaultdict
from datetime import datetime
from math import isfinite

from finscope_market_data.overnight import opening_activity_shift, opening_flat_history, opening_frozen_prices
from finscope_market_data.overnight import opening_liquidity, opening_marks, opening_quota, opening_shape
from finscope_market_data.overnight import opening_location_forward
from finscope_market_data.overnight import opening_resolution, opening_review, opening_update, opening_window
from finscope_market_data.overnight.models import MinuteBar

VERSION = 'opening-frozen-comparison-v1'
FIELDS = ('primary', 'trial')


def capture(db, through, count, *, flat_history=False, activity_shift=False):
    flat_history = flat_history or activity_shift
    evidence = []
    report = opening_review.report(db, through, count=count, archive=evidence)
    for item in evidence:
        quotes = item['quotes']
        if not quotes:
            continue
        plan = item['plan']
        day = plan['day']
        if not any(opening_resolution.FIELD in q for q in quotes.values()):
            item['refit'] = opening_window.prepare(db, day)
        elif flat_history and not any(opening_flat_history.FIELD in q for q in quotes.values()):
            # The preceding trial already exists. Do not refit its calibration or replace its quotes.
            names = opening_window.codes(plan['groups'])
            dates = opening_flat_history.sessions(day)
            history = opening_update.history(db, names, day, start=dates[-1]) if dates else ()
            moves = ((d, c, y) for d, c, _, y in history)
            item['historyOnly'] = opening_flat_history.freeze(day, names, moves, plan['cohortModel']['trainingId'])
    inputs = {'report': report, 'evidence': evidence}
    if flat_history:
        inputs.update(flatHistoryVersion=opening_flat_history.VERSION, quotaVersion=opening_quota.VERSION)
        if activity_shift:
            inputs['activityShiftVersion'] = opening_activity_shift.VERSION
            if report.get('activityQuotaByStock'):
                inputs['activityQuotaVersion'] = opening_liquidity.ACTIVITY_VERSION
        if report.get('priceDirection'):
            inputs['priceComparisonVersion'] = opening_marks.VERSION
    return inputs


def _predictions(item, through, flat_history, activity_shift=False):
    plan, quotes = item['plan'], item['quotes']
    day = plan['day']
    if not opening_window.valid_plan(plan, day, through):
        raise ValueError('Invalid frozen plan')
    codes = opening_window.codes(plan['groups'])
    if not quotes.keys() <= set(codes):
        raise ValueError('Unlisted frozen quote')
    # If a trial was frozen, always keep that exact value. A later refit cannot replace it.
    frozen = all(opening_resolution.FIELD in q for q in quotes.values())
    refit = item.get('refit')
    mode = 'FROZEN_PAIR' if frozen else 'REFIT_ON_FROZEN_BAR'
    if not frozen:
        if (not refit or refit['day'] != day or refit['groups'] != plan['groups']
                or (refit['model'] and refit['model']['through'] >= day)
                or (refit.get('cohortModel') and refit['cohortModel']['through'] >= day)):
            raise ValueError('Invalid replay date, training cutoff or list')
    source = plan if frozen else refit
    history = None
    if flat_history:
        shape = (source.get('activityModel') or {}).get('shape') or {}
        resolution = shape.get('resolution')
        if resolution:
            if not frozen and not opening_resolution.valid(resolution, source.get('cohortModel') or {}, shape):
                raise ValueError('Invalid replay calibration')
            history = resolution.get('flatHistory')
            if frozen and history is None:
                history = item.get('historyOnly')
                mode = 'HISTORY_ON_FROZEN_RESOLUTION'
            if not opening_flat_history.valid(history, day, codes, source['cohortModel']['trainingId']):
                raise ValueError('Invalid stock flat history or trading sessions')
    if activity_shift and mode == 'FROZEN_PAIR' and not all(
            opening_activity_shift.FIELD in q for q in quotes.values()):
        mode = 'SHIFT_ON_FROZEN_HISTORY'
    rows = {}
    for code, quote in quotes.items():
        if not opening_window.verified_quote(plan, code, quote, through):
            raise ValueError('Invalid opening quote')
        if not frozen and opening_resolution.FIELD in quote:
            raise ValueError('Mixed frozen and refitted predictions')
        values = quote
        if not frozen:
            bar = MinuteBar.model_validate(quote['bar'])
            values = opening_window.forecast(refit, code, bar) if refit['model'] else {}
        trial = values.get(opening_resolution.FIELD)
        rows[code] = {'day': day, 'code': code, 'primary': quote['probability'], 'trial': trial,
                      'frozenAt': quote['frozenAt'], 'close': quote['bar']['close']}
        if flat_history:
            rows[code]['flatHistory'] = None
            if activity_shift:
                rows[code]['activityShift'] = None
            if trial is not None:
                bar = MinuteBar.model_validate(quote['bar'])
                check = opening_window.history_check(source['activityModel'], code, bar, trial, replay_history=history)
                computed = check.pop(opening_flat_history.FIELD)
                rows[code].update(check, flatHistory=values.get(opening_flat_history.FIELD, computed))
                if activity_shift:
                    if mode == 'FROZEN_PAIR':
                        rows[code]['activityShift'] = quote[opening_activity_shift.FIELD]
                    else:
                        rows[code]['activityShift'] = opening_window.activity_shift(
                            source['activityModel'], code, bar, values.get(opening_shape.SCORE), rows[code]['flatHistory'])
    return mode, rows


def _stats(rows, fields):
    settled = [r for r in rows if 'up' in r]
    paired = [r for r in settled if all(r[k] is not None for k in fields)]
    return {'quotes': len(rows), 'conflicts': sum(r.get('conflict', False) for r in rows),
            'actual': opening_marks.direction_scores(settled, ('primary',)).get('primary'),
            'paired': opening_marks.direction_scores(paired, fields),
            'verified': opening_marks.direction_scores([r for r in paired if r['verified']], fields)}


def _locations(studies, report, results):
    expected = report.get('openingLocationByStock', [])
    if not studies and not expected:
        return
    # Re-derive same-fee settlements (including conflicts) from the original windows.
    windows = [w for group in report['groups'] for w in group['windows']]
    ranked = opening_review.activity_quota_by_stock(windows)
    observed = opening_location_forward.by_stock(studies, ranked)
    count = sum(len(s['groups']) for s in studies)
    if not observed or observed != expected or sum(len(g['days']) for g in observed) != count:
        raise ValueError('Location results do not match sealed decisions and settlements')
    paired = {g['costBps']: g for g in results if g['mode'] == 'FROZEN_PAIR'}
    for group in observed:
        if group['costBps'] not in paired:
            raise ValueError('Missing sealed location pair')
        paired[group['costBps']]['openingLocation'] = group


def compare(inputs):
    flat_history = 'flatHistoryVersion' in inputs
    activity_shift = 'activityShiftVersion' in inputs
    if flat_history and inputs['flatHistoryVersion'] != opening_flat_history.VERSION:
        raise ValueError('Unknown flat history version')
    if 'quotaVersion' in inputs and (not flat_history or inputs['quotaVersion'] != opening_quota.VERSION):
        raise ValueError('Unknown opening quota version')
    fields = (*FIELDS, 'flatHistory') if flat_history else FIELDS
    if activity_shift:
        if not flat_history or inputs['activityShiftVersion'] != opening_activity_shift.VERSION:
            raise ValueError('Unknown activity shift version or missing flat history')
        fields = (*fields, 'activityShift')
    report = inputs['report']
    ranked = 'activityQuotaVersion' in inputs
    if ranked and (not activity_shift or inputs['activityQuotaVersion'] != opening_liquidity.ACTIVITY_VERSION
                   or 'quotaVersion' not in inputs or not report.get('activityQuotaByStock')):
        raise ValueError('Unknown activity quota version or missing comparison')
    if report.get('origin') != 'FORWARD':
        raise ValueError('Expected a forward settlement report')
    through = datetime.fromisoformat(report['through'])
    outcomes = defaultdict(set)
    for group in report['groups']:
        for window in group['windows']:
            for row in window['rows']:
                if row['status'] == 'SETTLED':
                    move = row['actualMove']
                    if type(move) not in (int, float) or not isfinite(move) or move <= -1:
                        raise ValueError('Invalid realized return')
                    outcomes[window['day'], row['reportId']].add(
                        (row['code'], row['close'], row['probability'], move, row['verified']))
    sessions, groups = {}, defaultdict(list)
    studies = []
    for item in inputs['evidence']:
        plan = item['plan']
        day = plan['day']
        if day in sessions:
            raise ValueError('Duplicate frozen session')
        sessions[day] = {}
        if not item['quotes']:
            continue
        mode, forecasts = _predictions(item, through, flat_history, activity_shift)
        orders = {}
        if ranked and mode == 'FROZEN_PAIR' and through >= opening_window.bounds(day)[1]:
            orders = opening_liquidity.pooled(plan['groups'], item['quotes'])
        if ranked and 'locationStudy' in item:
            study = item['locationStudy']
            if not orders or not opening_location_forward.verified(study, plan, item['quotes'], through):
                raise ValueError('Invalid sealed opening location study')
            studies.append(study)
        if mode == 'REFIT_ON_FROZEN_BAR' and item['refit']['model']:
            refit = item['refit']
            sessions[day] = {'trainingThrough': refit['model']['through'],
                             'trainingChanged': any(plan.get(k, {}).get('trainingId')
                                                    != refit.get(k, {}).get('trainingId')
                                                    for k in ('model', 'cohortModel', 'activityModel')
                                                    if plan.get(k) and refit.get(k))}
        labels, cutoffs, names = defaultdict(set), defaultdict(list), {}
        for cutoff, group in plan['groups'].items():
            for row in group['rows']:
                if row['code'] in forecasts:
                    key = group['costBps'], row['code']
                    labels[key].update(outcomes[day, row['reportId']])
                    cutoffs[key].append(cutoff)
                    names[key] = row.get('name') or ''
        for (cost, code), results in labels.items():
            forecast = {**forecasts[code], 'name': names[cost, code], 'cutoffs': sorted(cutoffs[cost, code])}
            if cost in orders:
                decision = orders[cost][code]
                forecast.update({k: decision[k] for k in (*opening_liquidity.DECISIONS, opening_liquidity.SCORE)})
            if any((c, start, p) != (code, forecast['close'], forecast['primary']) for c, start, p, _, _ in results):
                raise ValueError('Settlement does not match the frozen first bar')
            if len(results) == 1:
                _, _, _, move, checked = results.pop()
                forecast.update(actualMove=move, up=move > 0, verified=checked)
            elif results:
                forecast['conflict'] = True
            groups[mode, cost].append(forecast)
    prices = opening_frozen_prices.index(inputs, through)
    results = []
    for (mode, fee), rows in sorted(groups.items()):
        daily = defaultdict(list)
        for row in rows:
            daily[row['day']].append(row)
        group = {'mode': mode, 'costBps': fee, **_stats(rows, fields), 'rows': rows,
                 'days': [{'day': d, **sessions[d], **_stats(daily[d], fields)} for d in sorted(daily, reverse=True)]}
        if activity_shift:
            paired = [r for r in rows if r['activityShift'] is not None]
            group['activityShiftChanges'] = opening_activity_shift.changes(
                paired, 'flatHistory', 'activityShift', 'actualMove')
        if 'quotaVersion' in inputs:
            closed = [(d, batch) for d, batch in daily.items() if through >= opening_window.bounds(d)[1]]
            if closed:
                group['flatHistoryQuota'] = opening_quota.compare(
                    closed, base='trial', trial='flatHistory', target='actualMove')
                if activity_shift:
                    group['activityShiftQuota'] = opening_quota.compare(
                        closed, base='flatHistory', trial='activityShift', target='actualMove')
                if comparison := opening_liquidity.compare_frozen(closed, target='actualMove'):
                    group['activityQuota'] = comparison
        if prices:
            check = opening_frozen_prices.compare(rows, prices, fields, quota='quotaVersion' in inputs)
            if check:
                group['priceCheck'] = check
        results.append(group)
    if ranked:
        expected = [(r['costBps'], r['comparison']) for r in report['activityQuotaByStock']]
        actual = [(g['costBps'], g['activityQuota']) for g in results if 'activityQuota' in g]
        if actual != expected:
            raise ValueError('Activity quota does not match the sealed lists')
        _locations(studies, report, results)
    return results
