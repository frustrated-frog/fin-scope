"""Fixed-size ranking checks for the merged tail list. No new forecasts or live recommendations."""
from math import fsum
from statistics import fmean

from finscope_market_data.overnight.opening_transfer_metrics import block_intervals
from finscope_market_data.overnight.tail_selection import MIN_PEERS
from finscope_market_data.overnight.tail_selection_review import leaders

LIMIT = 3


def _positions(rows, field):
    """Assign three slots before accessing any labels. Only the shared boundary is fractional."""
    if any(type(r[field]) not in (int, float) or not 0 <= r[field] <= 1 for r in rows):
        raise ValueError('Invalid morning leader probability')
    ordered = sorted(rows, key=lambda r: -r[field])
    return {c: LIMIT * p for c, p in leaders(ordered, field, LIMIT).items()}


def _observations(rows, target):
    labels = {(r['code'], r['cutoff']): r[target] for r in rows}
    if len({r['code'] for r in rows}) != len(rows) or any(
            y is not None and type(y) is not bool for y in labels.values()):
        raise ValueError('Expected unique morning stocks and binary or missing outcomes')
    return labels


def _day(versions, target):
    labels = _observations(versions[0]['latest'], target)
    orders = []
    for group in versions:
        rows = group['latest']
        if (group['day'] != versions[0]['day'] or group['targetDay'] != versions[0]['targetDay']
                or _observations(rows, target) != labels):
            raise ValueError('Mismatched morning lists or outcomes across schedules')
        if len(rows) >= MIN_PEERS:
            orders.append((_positions(rows, 'base'), _positions(rows, 'trial')))
    if not orders:
        return None
    outcomes = {code: y for (code, _), y in labels.items()}

    def weights(index):
        return {c: fmean(order[index].get(c, 0.) for order in orders) for c in outcomes}

    before, after = weights(0), weights(1)
    uniform = dict.fromkeys(outcomes, LIMIT / len(outcomes))
    result = {'tied': any(len(a) > LIMIT or len(b) > LIMIT for a, b in orders),
              'replaced': fmean(fsum(max(0., w - a.get(c, 0.)) for c, w in b.items()) for a, b in orders)}
    for name, allocation in [('base', before), ('trial', after), ('pool', uniform)]:
        result[name + 'Up'] = fsum(w for c, w in allocation.items() if outcomes[c] is True)
        result[name + 'Missing'] = fsum(w for c, w in allocation.items() if outcomes[c] is None)
    # A missing stock has one unknown result, even when its weight changes across schedules.
    for name, reference in [('gain', before), ('excess', uniform)]:
        delta = result['trialUp'] - result['baseUp' if name == 'gain' else 'poolUp']
        unseen = [after[c] - reference[c] for c, y in outcomes.items() if y is None]
        result[name] = delta
        result[name + 'Lower'] = delta + fsum(min(0., w) for w in unseen)
        result[name + 'Upper'] = delta + fsum(max(0., w) for w in unseen)
    return result


def _summarize(days):
    if not days:
        return None
    totals = {k: fsum(d[k] for d in days) for k in days[0] if k != 'tied'}
    changes = {k: [d[k] for d in days] for k in ('gain', 'excess')}
    intervals = block_intervals([LIMIT] * len(days), **changes)
    return dict(days=len(days), slots=LIMIT * len(days), **totals, **intervals)


def compare(schedules, target):
    """Use the same days across schedules. The strict comparison excludes ties in either ranking."""
    values = []
    short = 0
    previous = None
    for versions in zip(*schedules, strict=True):
        day = versions[0]['day']
        if previous and day <= previous:
            raise ValueError('Expected strictly ordered morning dates')
        previous = day
        summary = _day(versions, target)
        if summary is None:
            short += 1
        else:
            values.append(summary)
    return dict(limit=LIMIT, short=short, tied=sum(d['tied'] for d in values),
                strict=_summarize([d for d in values if not d['tied']]), shared=_summarize(values))
