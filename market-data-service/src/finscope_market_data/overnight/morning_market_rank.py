"""Offline composite of two controls from the same tail replay, in forecast order."""
from finscope_market_data.overnight import morning_intraday_rank as rank
from finscope_market_data.overnight import morning_intraday_replay as replay
from finscope_market_data.overnight import morning_intraday_review as review
from finscope_market_data.overnight import morning_market_shift as market
from finscope_market_data.overnight.morning_scan_replay import TARGETS

VERSION = 'overnight-morning-market-rank-v1'
REFERENCES = {'marketRank': 'base', 'vsPool': 'trial', 'vsRank': 'rank', 'vsMarket': 'market'}


def redistribute(adjusted, profiles):
    """Keep the market decision's slots and extremes, including its fallback to raw scores."""
    assigned = rank.redistribute(adjusted, profiles)
    if sorted(assigned.values()) != sorted(adjusted.values()):
        raise ValueError('The morning market adjustment quota changed')
    return assigned


def _matched(rows, before, adjusted, assigned):
    names = {r['code'] for r in rows}
    if len(names) != len(rows) or names != before.keys() or names != adjusted.keys():
        raise ValueError('Different morning market rank cohorts')
    return [{**r, 'rank': before[r['code']], 'market': adjusted[r['code']], 'marketRank': assigned[r['code']]}
            for r in rows]


def _mode(report, mode):
    intraday = report['intradayRank'][mode]['days']
    shifts = report['marketShift'][mode]['days']
    schedules = [s['groups'][mode]['days'] for s in report['schedules']]
    days, batches = [], []
    # Both controls already validated the original issues and outcomes in this replay.
    for info, shifted, entries in zip(intraday, shifts, zip(*schedules, strict=True), strict=True):
        day = info['day']
        if shifted['day'] != day or any(entry['day'] != day for entry in entries):
            raise ValueError('Different morning market rank dates')
        probabilities = [redistribute(values, info['profiles']) for values in shifted['probabilities']]
        days.append(dict(day=day, probabilities=probabilities))
        # Join outcomes only after every schedule has made its decision.
        versions = zip(entries, info['probabilities'], shifted['probabilities'], probabilities, strict=True)
        batches.append([_matched(entry['latest'], before, adjusted, assigned)
                        for entry, before, adjusted, assigned in versions])
    summary = {}
    for target in TARGETS:
        summary[target] = {}
        for name, reference in REFERENCES.items():
            daily = [[review.daily(rows, target, reference, 'marketRank') for rows in group] for group in batches]
            summary[target][name] = review.summarize(daily)
    return dict(days=days, summary=summary)


def compare(report):
    """For use only with both component replays computed on the current panel."""
    result = replay.metadata(report, VERSION)
    for field, version in (('intradayRank', rank.VERSION), ('marketShift', market.VERSION)):
        trial = report[field]
        if trial['version'] != version or trial['offsets'] != result['offsets']:
            raise ValueError('Incompatible morning market rank inputs')
    for mode in report['lists']:
        result[mode] = _mode(report, mode)
    return result
