"""Optional historical market control using previous-session packages and preselection snapshots."""
from datetime import date
from hashlib import sha256

from finscope_market_data.overnight import morning_intraday_replay as replay, morning_market_shift as shift
from finscope_market_data.overnight.tail_selection import CUTOFFS
from finscope_market_data.providers.tdx_package import TdxDailyPackageService

COMPARISONS = {'market': ('base', 'market'), 'marketVsPool': ('trial', 'market')}


def _previous(directory, day):
    """A dated local file proves the session, not when the data originally became available."""
    previous = date.fromisoformat(day)
    path = directory / (previous.strftime('%Y%m%d') + '.zip')
    if not path.is_file():
        return None, None
    raw = path.read_bytes()
    records = TdxDailyPackageService.parse_research_session(raw, previous)
    return shift.breadth(records), sha256(raw).hexdigest()


def contexts(panel, warmup, directory):
    dates, turnovers = panel.dates, panel.price_turnover
    if warmup < shift.HISTORY or len(turnovers) != len(dates) - 1:
        raise ValueError('Incomplete historical price scans')
    if not directory.is_dir():
        raise ValueError('Missing daily package directory')
    result = {}
    for i in range(warmup, len(dates) - 1):
        previous = str(dates[i - 1])
        breadth, fingerprint = _previous(directory, previous)
        window = turnovers[i - shift.HISTORY:i]
        activity = {cut: shift.activity([r[cut] for r in window], turnovers[i][cut]) for cut in CUTOFFS}
        result[str(dates[i])] = dict(previous=previous, packageId=fingerprint, breadth=breadth, activity=activity)
    return result


class _Sequence:
    """One running balance per retraining offset. The two scan modes never share balances."""

    def __init__(self, dates, contexts_by_day, offsets):
        self.dates = dates
        self.contexts = contexts_by_day
        self.counts = [0] * len(offsets)

    def decide(self, index, issues):
        context = self.contexts[str(self.dates[index])]
        scores, statuses, balances = [], [], []
        for rows, prior in zip(issues, self.counts, strict=True):
            values, current, status = shift.decide(rows, context['breadth'], context['activity'], prior)
            scores.append(values)
            statuses.append(status)
            balances.append(current)
        self.counts = balances
        return dict(probabilities=scores, statuses=statuses, differences=balances)


def compare(panel, report, directory):
    result = replay.metadata(report, shift.VERSION)
    result['contexts'] = contexts(panel, report['warmup'], directory)
    result['turnover'] = panel.price_turnover
    for mode in panel.lists:
        sequence = _Sequence(panel.dates, result['contexts'], result['offsets'])
        result[mode] = replay.evaluate_mode(panel, report, mode, decide=sequence.decide,
                                            field='market', comparisons=COMPARISONS)
    return result
