"""Compare walk-forward mixtures and identify when a low-confidence flag was informative."""
from statistics import fmean

from finscope_market_data.overnight import pool_fusion, pool_risk
from finscope_market_data.overnight.pool_metrics import settle, summarize_arm


def rosters(risk):
    return {'base': risk['lists']['balanced'], **risk['fusion']['lists']}


def daily(window, rows):
    risk = window['risk']
    fit = risk['fusion']
    lists = rosters(risk)
    base = {r['code']: r for r in risk['rows']}
    selected = []
    for item in fit['rows']:
        code = item['code']
        ranks = {k: v.index(code) + 1 for k, v in lists.items() if code in v}
        if not ranks:
            continue
        row = rows[code]
        selected.append({**item, 'name': row['name'], 'fixed': code in window['explorers'], 'ranks': ranks,
                         'base': {k: base[code][k] for k in ('up', 'down')},
                         'return': row.get('return'), 'missing': row.get('missing')})
    return {**{k: fit[k] for k in ('regime', 'weights', 'shifts', 'days', 'sameDays', 'samples', 'through')},
            'rows': selected}


def probability_metrics(values):
    result = {}
    for key, label in (('up', 1), ('down', -1)):
        errors = [r[key] - (y == label) for r, y in values]
        result[key + 'Brier'] = fmean(error * error for error in errors)
        result[key + 'Bias'] = fmean(errors)
    return result


def observations(window):
    risk = window['risk']
    actual = {r['code']: pool_risk.classify(r['return']) for r in window['rows'] if 'return' in r}
    original = {r['code']: r for r in risk['rows']}
    return [({**row, 'base': original[row['code']]}, actual[row['code']])
            for row in risk['fusion']['rows'] if row['code'] in actual]


def confidence(days):
    pairs = []
    for obs in days:
        buckets = {name: [(row['calibrated'], y) for row, y in obs if bool(row['flags']) == low]
                   for name, low in (('flagged', True), ('other', False))}
        if all(buckets.values()):
            pairs.append(buckets)
    result = {'days': len(pairs)}
    if pairs:
        for name in ('flagged', 'other'):
            buckets = [p[name] for p in pairs]
            scores = [probability_metrics(b) for b in buckets]
            result[name] = {'count': sum(map(len, buckets)),
                            'up': fmean(fmean(y == 1 for _, y in b) for b in buckets),
                            'down': fmean(fmean(y == -1 for _, y in b) for b in buckets),
                            'error': fmean((s['upBrier'] + s['downBrier']) / 2 for s in scores)}
    return result


def group(windows, scope):
    paired = [value for w in windows if (value := settle(w, rosters(w['risk'])))]
    days = [obs for w in windows if (obs := observations(w))]
    arms = {}
    for arm in ('base', *pool_fusion.ARMS):
        summary = summarize_arm(paired, arm)
        if days:
            key = 'calibrated' if arm == 'guarded' else arm
            scores = [probability_metrics([(row[key], y) for row, y in obs]) for obs in days]
            summary.update({k: fmean(s[k] for s in scores) for k in scores[0]})
        arms[arm] = summary
    return {'scope': scope, 'windows': len(windows), 'paired': len(paired), 'arms': arms,
            'evaluated': len(days), 'count': sum(map(len, days)), 'confidence': confidence(days),
            'updated': sum(w['risk']['fusion']['days'] > 0 for w in windows),
            'importedLater': sum('flow' in w['risk']['fusion']['weights']
                                 and w['risk']['adaptive']['context']['flowReceivedAt'] > w['risk']['asOf']
                                 for w in windows)}


def summary(ready):
    buckets = {'ALL': [], 'UPDATED': [], 'COLD': [], 'BROAD_UP': [], 'MIXED': [], 'BROAD_DOWN': []}
    for w in ready:
        fit = w['risk'].get('fusion')
        if fit:
            buckets['ALL'].append(w)
            buckets['UPDATED' if fit['days'] else 'COLD'].append(w)
            buckets[fit['regime']].append(w)
    return {'version': pool_fusion.VERSION, 'minNames': pool_risk.MIN_NAMES, 'priorDays': pool_fusion.PRIOR_DAYS,
            'smallMargin': pool_fusion.SMALL_MARGIN, 'wideRange': pool_fusion.WIDE_RANGE,
            'groups': [group(windows, scope) for scope, windows in buckets.items() if windows or scope == 'ALL']}
