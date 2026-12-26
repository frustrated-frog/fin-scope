"""Optional fixed-quota replay. Prices from the following session enter only the paired review."""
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


def _assign(latest, profiles, settled):
    before = {c: r['base'] for c, r in latest.items()}
    after = rank.redistribute(before, profiles)
    if sorted(before.values()) != sorted(after.values()):
        raise ValueError('Morning probabilities changed during reassignment')
    if len(settled) != len(latest) or {r['code'] for r in settled} != latest.keys():
        raise ValueError('Missing or duplicated morning outcomes')
    for row in settled:
        parent = latest[row['code']]
        if any(row[k] != parent[k] for k in ('cutoff', 'base', 'trial')):
            raise ValueError('Inconsistent morning forecast before settlement')
        if any(row[t] is not None and type(row[t]) is not bool for t in TARGETS):
            raise ValueError('Invalid morning label')
    return after


def _day(panel, index, entries):
    latest = _latest(entries[0]['issued'])
    profiles = _profiles(panel, index, latest)
    day, target = str(panel.dates[index]), str(panel.dates[index + 1])
    calls, versions = [], []
    labels = None
    for entry in entries:
        issued = _latest(entry['issued'])
        if (entry['day'] != day or entry['targetDay'] != target
                or {c: r['cutoff'] for c, r in issued.items()} != {c: r['cutoff'] for c, r in latest.items()}):
            raise ValueError('Different morning issues across schedules')
        assigned = _assign(issued, profiles, entry['latest'])
        matched = {r['code']: tuple(r[t] for t in TARGETS) for r in entry['latest']}
        if labels is not None and labels != matched:
            raise ValueError('Different morning outcomes across schedules')
        labels = matched
        calls.append(assigned)
        versions.append([dict(r, rank=assigned[r['code']]) for r in entry['latest']])
    return dict(day=day, profiles=profiles, probabilities=calls), versions


def compare(panel, report):
    schedules = report['schedules']
    offsets = [s['offset'] for s in schedules]
    if not offsets or offsets[0] != 0 or len(set(offsets)) != len(offsets):
        raise ValueError('Expected the original morning fit followed by distinct offsets')
    result = dict(version=rank.VERSION, origin='REPLAY', eligible=False, prospective=False,
                  offsets=offsets, resamples=review.RESAMPLES)
    for mode in panel.lists:
        histories = [s['groups'][mode]['days'] for s in schedules]
        indices = range(report['warmup'], len(panel.dates) - 1)
        days, batches = [], []
        for index, entries in zip(indices, zip(*histories, strict=True), strict=True):
            evidence, versions = _day(panel, index, entries)
            days.append(evidence)
            batches.append(versions)
        summary = {}
        for target in TARGETS:
            summary[target] = {}
            for name, (before, after) in COMPARISONS.items():
                daily = [[review.daily(rows, target, before, after) for rows in group] for group in batches]
                summary[target][name] = review.summarize(daily)
        result[mode] = dict(days=days, summary=summary)
    return result
