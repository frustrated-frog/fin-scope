"""Compare decisions on the same sealed first bars without rewriting historical scores."""
from collections import defaultdict
from datetime import datetime
from math import isfinite

from finscope_market_data.overnight import opening_marks, opening_resolution, opening_review, opening_window
from finscope_market_data.overnight.models import MinuteBar

VERSION = 'opening-frozen-comparison-v1'
FIELDS = ('primary', 'trial')


def capture(db, through, count):
    evidence = []
    report = opening_review.report(db, through, count=count, archive=evidence)
    for item in evidence:
        if item['quotes'] and not any(opening_resolution.FIELD in q for q in item['quotes'].values()):
            item['refit'] = opening_window.prepare(db, item['plan']['day'])
    return {'report': report, 'evidence': evidence}


def _predictions(item, through):
    plan, quotes = item['plan'], item['quotes']
    day = plan['day']
    if not opening_window.valid_plan(plan, day, through):
        raise ValueError('Invalid frozen plan')
    if not quotes.keys() <= set(opening_window.codes(plan['groups'])):
        raise ValueError('Unlisted frozen quote')
    # If a trial was frozen, always keep that exact value. A later refit cannot replace it.
    frozen = all(opening_resolution.FIELD in q for q in quotes.values())
    refit = item.get('refit')
    if not frozen:
        if (not refit or refit['day'] != day or refit['groups'] != plan['groups']
                or (refit['model'] and refit['model']['through'] >= day)
                or (refit.get('cohortModel') and refit['cohortModel']['through'] >= day)):
            raise ValueError('Invalid replay date, training cutoff or list')
    rows = {}
    for code, quote in quotes.items():
        if not opening_window.verified_quote(plan, code, quote, through):
            raise ValueError('Invalid opening quote')
        if frozen:
            trial = quote[opening_resolution.FIELD]
        elif opening_resolution.FIELD in quote:
            raise ValueError('Mixed frozen and refitted predictions')
        elif refit['model']:
            bar = MinuteBar.model_validate(quote['bar'])
            trial = opening_window.forecast(refit, code, bar).get(opening_resolution.FIELD)
        else:
            trial = None
        rows[code] = {'day': day, 'code': code, 'primary': quote['probability'], 'trial': trial,
                      'frozenAt': quote['frozenAt'], 'close': quote['bar']['close']}
    return ('FROZEN_PAIR' if frozen else 'REFIT_ON_FROZEN_BAR'), rows


def _stats(rows):
    settled = [r for r in rows if 'up' in r]
    paired = [r for r in settled if r['trial'] is not None]
    return {'quotes': len(rows), 'conflicts': sum(r.get('conflict', False) for r in rows),
            'actual': opening_marks.direction_scores(settled, ('primary',)).get('primary'),
            'paired': opening_marks.direction_scores(paired, FIELDS),
            'verified': opening_marks.direction_scores([r for r in paired if r['verified']], FIELDS)}


def compare(inputs):
    report = inputs['report']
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
    for item in inputs['evidence']:
        plan = item['plan']
        day = plan['day']
        if day in sessions:
            raise ValueError('Duplicate frozen session')
        sessions[day] = {}
        if not item['quotes']:
            continue
        mode, forecasts = _predictions(item, through)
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
            if any((c, start, p) != (code, forecast['close'], forecast['primary']) for c, start, p, _, _ in results):
                raise ValueError('Settlement does not match the frozen first bar')
            if len(results) == 1:
                _, _, _, move, checked = results.pop()
                forecast.update(actualMove=move, up=move > 0, verified=checked)
            elif results:
                forecast['conflict'] = True
            groups[mode, cost].append(forecast)
    return [{'mode': mode, 'costBps': fee, **_stats(rows), 'rows': rows,
             'days': [{'day': d, **sessions[d], **_stats([r for r in rows if r['day'] == d])}
                      for d in sorted({r['day'] for r in rows}, reverse=True)]}
            for (mode, fee), rows in sorted(groups.items())]
