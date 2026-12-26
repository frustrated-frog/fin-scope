"""Compare two stock rankings under the same forecast quota and re-fit dates."""
import lightgbm as lgb
import numpy as np

from finscope_market_data.overnight import morning_intraday_rank, morning_intraday_replay as replay
from finscope_market_data.overnight import morning_peer_features as features, morning_peer_rank as rank
from finscope_market_data.overnight.morning_scan_replay import REFRESH, WARMUP
from finscope_market_data.overnight.tail_selection import CUTOFFS

COMPARISONS = {'peer': ('base', 'peer'), 'vsRank': ('rank', 'peer')}


def _marks(panel, x, model, cut, begin, stop):
    keys = []
    for i in range(begin, stop):
        names = {r['code'] for lists in panel.lists.values() for r in lists[i][cut]}
        keys.extend((i, c) for c in sorted(names) if np.isfinite(x[i, panel.index[c], 0]))
    if not keys:
        return {}
    rows = np.stack([x[i, panel.index[c]] for i, c in keys])
    scores = model.predict(rows, num_threads=1).tolist()
    return dict(zip(keys, scores, strict=True))


def _schedule(panel, bank, schedule):
    offset, last = schedule['offset'], len(panel.dates) - 1
    if type(offset) is not int or not 0 <= offset < REFRESH:
        raise ValueError('Invalid morning stock training offset')
    marks, fits = {cut: {} for cut in CUTOFFS}, []
    windows = [(t, cut) for t in range(WARMUP - (-offset) % REFRESH, last, REFRESH) for cut in CUTOFFS]
    for (start, cut), base in zip(windows, schedule['fits'], strict=True):
        first, stop = max(start, WARMUP), min(last, start + REFRESH)
        if (base['cutoff'] != cut or base['asOf'] != panel.dates[start]
                or base['first'] != panel.dates[first] or base['last'] != panel.dates[stop - 1]):
            raise ValueError('Different morning stock re-fit dates')
        model, audit = rank.fit(bank[cut], panel.prices, start, panel.dates)
        fits.append(dict(cutoff=cut, first=base['first'], last=base['last'], **audit))
        marks[cut].update(_marks(panel, bank[cut], model, cut, first, stop))
    return marks, dict(offset=offset, fits=fits)


def _decision(index, issues, schedules):
    """Use issued rows only. Settlement and the competing rank are joined separately for review."""
    scores, probabilities = [], []
    for rows, marks in zip(issues, schedules, strict=True):
        latest = {r['code']: r for r in rows}
        before = {c: r['base'] for c, r in latest.items()}
        values = {c: marks[r['cutoff']].get((index, c)) for c, r in latest.items()}
        after = rank.redistribute(before, values)
        if sorted(before.values()) != sorted(after.values()):
            raise ValueError('Morning stock ranking changed the probability distribution')
        scores.append(values)
        probabilities.append(after)
    return dict(scores=scores, probabilities=probabilities)


def _reference(report, mode):
    """Add the simpler rank to copies of the outcomes without editing the parent report."""
    control = report['intradayRank'][mode]['days']
    groups = []
    for i, schedule in enumerate(report['schedules']):
        history = []
        for step, ref in zip(schedule['groups'][mode]['days'], control, strict=True):
            if step['day'] != ref['day'] or len(ref['probabilities']) != len(report['schedules']):
                raise ValueError('Different morning stock comparison dates')
            rows, baseline = step['latest'], ref['probabilities'][i]
            if ({r['code'] for r in rows} != baseline.keys()
                    or sorted(r['base'] for r in rows) != sorted(baseline.values())):
                raise ValueError('Different morning stock comparison lists')
            latest = [{**r, 'rank': baseline[r['code']]} for r in rows]
            history.append({**step, 'latest': latest})
        groups.append({'groups': {mode: {'days': history}}})
    return dict(warmup=WARMUP, schedules=groups)


def compare(panel, prefixes, report):
    result = replay.metadata(report, rank.VERSION)
    control = report['intradayRank']
    if (control['version'] != morning_intraday_rank.VERSION or control['offsets'] != result['offsets']
            or report['warmup'] != WARMUP or report['refresh'] != REFRESH):
        raise ValueError('Incompatible morning stock comparison')
    rolling = features.history(panel.mornings)
    bank = {cut: features.inputs(panel.x[cut], prefixes[cut], rolling) for cut in CUTOFFS}
    schedules, audit = zip(*(_schedule(panel, bank, s) for s in report['schedules']), strict=True)
    result.update(columns=list(features.COLUMNS), library=lgb.__version__, rounds=rank.ROUNDS, schedules=list(audit))

    def decide(index, issues):
        return _decision(index, issues, schedules)

    for mode in panel.lists:
        result[mode] = replay.evaluate_mode(panel, _reference(report, mode), mode, decide=decide,
                                            field='peer', comparisons=COMPARISONS)
    return result
