"""Selection coverage, missed winners and equal-capacity trials, separate from trade returns."""
from collections import Counter, defaultdict
import logging
from statistics import fmean

from finscope_market_data.overnight import pool_attribution, pool_outcomes, pool_risk, pool_risk_review
from finscope_market_data.overnight.pool_trial import VERSION

logger = logging.getLogger(__name__)
STRONG = pool_risk.THRESHOLD
EXAMPLES = 10


def counts(rows):
    values = [r['return'] for r in rows if 'return' in r]
    return {'count': len(rows), 'settled': len(values), 'up': sum(x > 0 for x in values),
            'strong': sum(x >= STRONG for x in values), 'weak': sum(x <= -STRONG for x in values),
            'mean': fmean(values) if values else None}


def exclusion(row):
    reasons = row['reasons']
    if not reasons:
        return 'UNKNOWN'
    if len(reasons) == 1:
        return reasons[0]
    return 'MULTIPLE'


def compare(windows):
    """Fix both lists before observing outcomes. One vote per day, no replacement for missing prices."""
    paired, changed = [], 0
    for window in windows:
        base, alt = [counts([r for r in window['rows'] if r[arm]]) for arm in ('selected', 'alternate')]
        if any(g['count'] != g['settled'] for g in (base, alt)):
            continue
        changed += any(r['selected'] != r['alternate'] for r in window['rows'])
        paired.append((base, alt))
    result = {'days': len(paired), 'changed': changed, 'windows': len(windows)}
    if not paired:
        return result
    for i, name in enumerate(('base', 'alternate')):
        series = [pair[i] for pair in paired]
        result[name] = {'mean': fmean(g['mean'] for g in series),
                        'upRate': fmean(g['up'] / g['count'] for g in series),
                        'strong': sum(g['strong'] for g in series), 'weak': sum(g['weak'] for g in series)}
    diffs = [a['mean'] - b['mean'] for b, a in paired]
    result['better'] = sum(d > 1e-12 for d in diffs)
    result['withoutBest'] = fmean(sorted(diffs)[:-1]) if len(diffs) > 1 else None
    return result


def matched(windows):
    # Same session, same feed, same strength requirements on both sides of the selection boundary.
    pairs = []
    for w in windows:
        qualified = [r for r in w['rows'] if r['qualified'] and 'return' in r]
        inside = counts([r for r in qualified if r['selected']])
        outside = counts([r for r in qualified if not r['selected']])
        if inside['settled'] and outside['settled']:
            pairs.append((inside, outside))
    result = {'days': len(pairs)}
    if pairs:
        for i, name in enumerate(('inside', 'outside')):
            result[name] = {'mean': fmean(p[i]['mean'] for p in pairs),
                            'upRate': fmean(p[i]['up'] / p[i]['settled'] for p in pairs),
                            'strongRate': fmean(p[i]['strong'] / p[i]['settled'] for p in pairs),
                            'weakRate': fmean(p[i]['weak'] / p[i]['settled'] for p in pairs)}
    return result


def examples(missed):
    return [{k: r[k] for k in ('code', 'name', 'reasons', 'eligible', 'alternate', 'close', 'nextClose',
                                'return', 'changePct', 'qualified')} for r in missed[:EXAMPLES]]


def day_summary(window):
    outside = [r for r in window['rows'] if not r['selected']]
    missed = sorted((r for r in outside if r.get('return', 0) >= STRONG), key=lambda r: (-r['return'], r['code']))
    return {'day': window['day'], 'target': window['target'], 'snapshotAt': window['snapshotAt'],
            'source': window['source'], 'examples': examples(missed), 'outside': counts(outside),
            'qualifiedExamples': examples([r for r in missed if r['qualified']]),
            'qualified': counts([r for r in outside if r['qualified']]),
            'selected': counts([r for r in window['rows'] if r['selected']]),
            'missing': dict(Counter(r['missing'] for r in window['rows'] if 'missing' in r))}


def group_summary(key, windows):
    origin, cutoff, size = key
    rows = [r for w in windows for r in w['rows']]
    selected = [r for r in rows if r['selected']]
    outside = [r for r in rows if not r['selected']]
    reasons = defaultdict(list)
    for row in outside:
        reasons[exclusion(row)].append(row)
    # Coverage among resolved names only. The equal-budget comparison has stricter complete-pair rules.
    return {'origin': origin, 'cutoff': cutoff, 'size': size, 'start': windows[0]['day'], 'end': windows[-1]['day'],
            'selected': counts(selected), 'outside': counts(outside),
            'eligible': counts([r for r in outside if r['eligible'] is True]),
            'qualified': counts([r for r in outside if r['qualified']]), 'matched': matched(windows),
            'unknownEligibility': sum(r['eligible'] is None for r in outside),
            'reasons': [{'name': name, **counts(bucket)} for name, bucket in sorted(reasons.items())],
            'missing': dict(Counter(r['missing'] for r in rows if 'missing' in r)),
            'attribution': pool_attribution.summarize(windows, counts),
            'comparison': compare(windows), 'days': [day_summary(w) for w in reversed(windows)]}


def evaluate(db, directories, through, *, strict=True):
    scans, skipped = pool_outcomes.scans(db, through)
    prices, sources = pool_outcomes.packages(scans, directories, through)
    windows = [pool_outcomes.measure(w, prices, sources, through) for w in scans]
    pool_attribution.attach(db, windows, through)
    groups = defaultdict(list)
    for window in windows:
        groups[window['origin'], window['cutoff'], len(window['trial']['base'])].append(window)
    summary = {'version': VERSION, 'through': through.isoformat(), 'strongThreshold': STRONG,
               'skipped': skipped, 'groups': [group_summary(key, group) for key, group in sorted(groups.items())]}
    try:
        pool_risk_review.attach(db, scans, windows, sources, through)
        for group in summary['groups']:
            key = group['origin'], group['cutoff'], group['size']
            group['risk'] = pool_risk_review.summary(groups[key])
    except Exception as error:
        if strict:
            raise
        logger.exception('Could not review large overnight moves')
        summary['riskError'] = type(error).__name__
    return {'summary': summary, 'windows': windows, 'sources': sources}


def dashboard(store, directories, through):
    with store.connect() as db:
        return evaluate(db, directories, through, strict=False)['summary']
