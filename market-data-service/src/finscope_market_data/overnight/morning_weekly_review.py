"""Rebuild weekly decisions from sealed inputs before joining any next-session outcomes."""
from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import morning_intraday_rank as rank, morning_intraday_replay as replay
from finscope_market_data.overnight import morning_intraday_review as review, morning_market_rank
from finscope_market_data.overnight import morning_market_shift as market, morning_scan_replay as scan
from finscope_market_data.overnight import morning_weekly_schedule as schedule
from finscope_market_data.overnight.tail_selection import CUTOFFS

VERSION = 'overnight-morning-weekly-audit-v1'
OPTIONS = {'intradayRank': rank.VERSION, 'marketShift': market.VERSION, 'marketRank': morning_market_rank.VERSION}


def _comparisons(report, plan):
    versions = OPTIONS.copy()
    pairs = {'refresh': ('original', 'base'), 'pool': ('base', 'trial')}
    if 'intradayRank' in report:
        pairs['rank'] = ('base', 'rank')
    if 'marketShift' in report:
        pairs['market'] = ('base', 'market')
    if 'marketRank' in report:
        if 'rank' not in pairs or 'market' not in pairs:
            raise ValueError('Missing market ranking controls')
        pairs.update(marketRank=('base', 'marketRank'), vsMarket=('market', 'marketRank'))
    if 'peerRank' in report:
        from finscope_market_data.overnight import morning_peer_rank
        if 'rank' not in pairs:
            raise ValueError('Missing stock ranking control')
        versions['peerRank'] = morning_peer_rank.VERSION
        pairs.update(peer=('base', 'peer'), vsRank=('rank', 'peer'))
    for key, version in versions.items():
        if key not in report:
            continue
        component = report[key]
        schedule.require_replay(component, version)
        if component['offsets'] != list(schedule.OFFSETS):
            raise ValueError('Different weekly comparison offsets')
        for mode in report['lists']:
            if [d['day'] for d in component[mode]['days']] != [p['day'] for p in plan]:
                raise ValueError('Different weekly comparison dates')
    return pairs


def _contexts(report, plan):
    if 'marketShift' not in report:
        return {}
    shift = report['marketShift']
    turnover, contexts = shift['turnover'], shift['contexts']
    dates = report['source']['sessions']
    if len(turnover) != len(dates) - 1 or set(contexts) != set(dates[scan.WARMUP:-1]):
        raise ValueError('Missing weekly market history')
    for i, step in enumerate(plan, scan.WARMUP):
        context = contexts[step['day']]
        history = turnover[i - market.HISTORY:i]
        activity = {c: market.activity([a[c] for a in history], turnover[i][c]) for c in CUTOFFS}
        breadth = context['breadth']
        if (context['previous'] != dates[i - 1] or context['activity'] != activity
                or (breadth is not None and (not context['packageId'] or number(breadth) is None
                                             or not 0 <= breadth <= 1))):
            raise ValueError('Inconsistent weekly market inputs')
    return contexts


def _issue(lists, index, issued):
    # Recreate both complete cutoffs, before merging names. Missing features may mean fewer issues.
    marks = {cut: {} for cut in CUTOFFS}
    for row in issued:
        cut = row['cutoff']
        key = index, row['code']
        if cut not in marks or key in marks[cut]:
            raise ValueError('Unexpected or duplicate weekly issue')
        marks[cut][key] = row['base']
    if scan.issue(lists[index], marks, index) != issued:
        raise ValueError('Different weekly list or same-cutoff shrinkage')
    return {r['code']: r for r in issued}


def _decide(report, mode, step, j, issued, contexts, balance):
    offset = step['offset']
    latest = _issue(report['lists'][mode], scan.WARMUP + j, issued)
    before = {code: r['base'] for code, r in latest.items()}
    values = {'base': before, 'trial': {code: r['trial'] for code, r in latest.items()}}
    evidence = {}
    if 'intradayRank' in report:
        intraday = report['intradayRank'][mode]['days'][j]
        profiles = intraday['profiles']
        values['rank'] = rank.redistribute(before, profiles)
        if values['rank'] != intraday['probabilities'][offset]:
            raise ValueError('Cannot reproduce weekly intraday ranking')
    if 'peerRank' in report:
        from finscope_market_data.overnight import morning_peer_rank
        peer = report['peerRank'][mode]['days'][j]
        values['peer'] = morning_peer_rank.redistribute(before, peer['scores'][offset])
        if values['peer'] != peer['probabilities'][offset]:
            raise ValueError('Cannot reproduce weekly stock ranking')
    if contexts:
        # The saved market probabilities carry a different offset's cumulative count.
        context = contexts[step['day']]
        adjusted, balance, status = market.decide(issued, context['breadth'], context['activity'], balance)
        values['market'] = adjusted
        evidence.update(difference=balance, status=status)
        if 'marketRank' in report:
            values['marketRank'] = morning_market_rank.redistribute(adjusted, profiles)
    return dict(day=step['day'], probabilities=values, **evidence), balance


def _settle(lists, index, entries, decision, step):
    keys = [(r['code'], r['cutoff']) for r in entries[0]['issued']]
    labels = None
    for entry in entries:
        if (entry['day'] != step['day'] or entry['targetDay'] != step['targetDay']
                or [(r['code'], r['cutoff']) for r in entry['issued']] != keys):
            raise ValueError('Different weekly issues')
        latest = _issue(lists, index, entry['issued'])
        outcomes = replay._verify(latest, entry['latest'])
        if labels is not None and labels != outcomes:
            raise ValueError('Different weekly outcomes')
        labels = outcomes
    original = {r['code']: r['base'] for r in entries[0]['latest']}
    values = decision['probabilities']
    return [dict(code=c, original=original[c], **dict(zip(scan.TARGETS, outcomes, strict=True)),
                 **{method: scores[c] for method, scores in values.items()}) for c, outcomes in labels.items()]


def _mode(report, mode, plan, contexts, comparisons):
    histories = [s['groups'][mode]['days'] for s in report['schedules']]
    aligned = list(zip(*histories, strict=True))
    decisions, balance = [], 0
    for j, (step, entries) in enumerate(zip(plan, aligned, strict=True)):
        issued = entries[step['offset']]['issued']
        decision, balance = _decide(report, mode, step, j, issued, contexts, balance)
        decisions.append(decision)
    # Only after decisions for the full path are fixed, attach outcomes and score on the identical cohort.
    batches = [_settle(report['lists'][mode], scan.WARMUP + j, aligned[j], decisions[j], step)
               for j, step in enumerate(plan)]
    summary = {t: {} for t in scan.TARGETS}
    for target in scan.TARGETS:
        for name, (before, after) in comparisons.items():
            paired = review.summarize([[review.daily(rows, target, before, after)] for rows in batches])
            summary[target][name] = dict(days=paired['days'], **paired['primary']) if paired else None
    return dict(days=decisions, summary=summary)


def audit(report):
    plan = schedule.plan(report)
    comparisons = _comparisons(report, plan)
    contexts = _contexts(report, plan)
    modes = {mode: _mode(report, mode, plan, contexts, comparisons) for mode in report['lists']}
    return dict(version=VERSION, origin='REPLAY', eligible=False, prospective=False, resamples=review.RESAMPLES,
                plan=plan, comparisons={k: list(v) for k, v in comparisons.items()}, modes=modes)
