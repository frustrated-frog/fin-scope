"""Score original tail issues in date order. Only the paired review has access to next-day outcomes."""
from finscope_market_data.overnight import morning_intraday_rank as rank
from finscope_market_data.overnight import morning_intraday_review as review
from finscope_market_data.overnight.morning_scan_replay import TARGETS
from finscope_market_data.overnight.tail_selection import CUTOFFS

COMPARISONS = {'pool': ('base', 'trial'), 'rank': ('base', 'rank'), 'rankVsPool': ('trial', 'rank')}


def _latest(issued):
    latest = {}
    for row in issued:
        code, cut = row['code'], row['cutoff']
        if cut not in CUTOFFS or (code in latest and latest[code]['cutoff'] >= cut):
            raise ValueError('Duplicate or out-of-order morning issue')
        latest[code] = row
    return latest


def _profiles(panel, index, latest):
    start = index + 1 - rank.SESSIONS
    if start < 0:
        raise ValueError('Insufficient exchange dates for morning histories')
    result = {}
    for code, row in latest.items():
        j = panel.index[code]
        pair = rank.profile(panel.x[row['cutoff']][index, j], panel.mornings[start:index + 1, j])
        result[code] = list(pair) if pair is not None else None
    return result


def _ranking(panel, index, issues):
    profiles = _profiles(panel, index, _latest(issues[0]))
    calls = []
    for issued in issues:
        before = {c: r['base'] for c, r in _latest(issued).items()}
        after = rank.redistribute(before, profiles)
        if sorted(before.values()) != sorted(after.values()):
            raise ValueError('Morning probabilities changed during reassignment')
        calls.append(after)
    return dict(profiles=profiles, probabilities=calls)


def _verify(latest, settled):
    if len(settled) != len(latest) or {r['code'] for r in settled} != latest.keys():
        raise ValueError('Missing or duplicated morning outcomes')
    for row in settled:
        parent = latest[row['code']]
        if any(row[k] != parent[k] for k in ('cutoff', 'base', 'trial')):
            raise ValueError('Inconsistent morning forecast before settlement')
        if any(row[t] is not None and type(row[t]) is not bool for t in TARGETS):
            raise ValueError('Invalid morning label')
    return {r['code']: tuple(r[t] for t in TARGETS) for r in settled}


def _day(panel, index, entries, *, decide=None, field='rank'):
    day, target = str(panel.dates[index]), str(panel.dates[index + 1])
    issues = [e['issued'] for e in entries]
    keys = [[(r['code'], r['cutoff']) for r in group] for group in issues]
    if (any(e['day'] != day or e['targetDay'] != target for e in entries)
            or any(sequence != keys[0] for sequence in keys[1:])):
        raise ValueError('Different morning issues across schedules')
    evidence = _ranking(panel, index, issues) if decide is None else decide(index, issues)
    labels, versions = None, []
    for entry, assigned in zip(entries, evidence['probabilities'], strict=True):
        matched = _verify(_latest(entry['issued']), entry['latest'])
        if matched.keys() != assigned.keys() or (labels is not None and labels != matched):
            raise ValueError('Different morning outcomes across schedules')
        labels = matched
        versions.append([{**r, field: assigned[r['code']]} for r in entry['latest']])
    return dict(day=day, **evidence), versions


def evaluate_mode(panel, report, mode, *, decide=None, field='rank', comparisons=COMPARISONS):
    histories = [s['groups'][mode]['days'] for s in report['schedules']]
    indices = range(report['warmup'], len(panel.dates) - 1)
    days, batches = [], []
    for index, entries in zip(indices, zip(*histories, strict=True), strict=True):
        evidence, versions = _day(panel, index, entries, decide=decide, field=field)
        days.append(evidence)
        batches.append(versions)
    summary = {}
    for target in TARGETS:
        summary[target] = {}
        for name, (before, after) in comparisons.items():
            daily = [[review.daily(rows, target, before, after) for rows in group] for group in batches]
            summary[target][name] = review.summarize(daily)
    return dict(days=days, summary=summary)


def metadata(report, version):
    offsets = [s['offset'] for s in report['schedules']]
    if not offsets or offsets[0] != 0 or len(set(offsets)) != len(offsets):
        raise ValueError('Expected the original morning fit followed by distinct offsets')
    return dict(version=version, origin='REPLAY', eligible=False, prospective=False,
                offsets=offsets, resamples=review.RESAMPLES)


def compare(panel, report):
    result = metadata(report, rank.VERSION)
    for mode in panel.lists:
        result[mode] = evaluate_mode(panel, report, mode)
    return result
