"""Choose one synchronous re-fit per exchange week from an exhaustive morning scan."""
from datetime import date

from finscope_market_data.overnight import continuation, morning_pool, morning_scan_replay as scan
from finscope_market_data.overnight import opening_scan_replay
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS

OFFSETS = tuple(range(scan.REFRESH))


def require_replay(report, version):
    if (report['version'] != version or report['origin'] != 'REPLAY'
            or report['eligible'] is not False or report['prospective'] is not False):
        raise ValueError('Expected an offline morning replay only')


def _dates(report):
    require_replay(report, scan.VERSION)
    source, lists = report['source'], report['lists']
    dates = source['sessions']
    if (report['trial'] != morning_pool.VERSION or report['warmup'] != scan.WARMUP
            or report['refresh'] != scan.REFRESH or report['lookback'] != scan.LOOKBACK
            or len(dates) <= scan.WARMUP + 1 or set(lists) != {'price', 'volume'}
            or any(len(rows) != len(dates) - 1 for rows in lists.values())
            or source['listsId'] != digest(lists)):
        raise ValueError('Invalid morning scan settings or lists')
    first, last = date.fromisoformat(source['first']), date.fromisoformat(source['last'])
    if dates != list(opening_scan_replay.sessions(first, last)):
        raise ValueError('Missing or unexpected exchange sessions')
    return dates


def _check_fit(fit, dates, start, cut, peer):
    first = dates[max(start, scan.WARMUP)]
    last = dates[min(start + scan.REFRESH, len(dates) - 1) - 1]
    if (fit['asOf'], fit['cutoff'], fit['first'], fit['last']) != (dates[start], cut, first, last):
        raise ValueError('Unexpected morning re-fit window')
    history = dates[max(0, start - scan.LOOKBACK):start]
    audit = fit if peer else fit['audit']
    if peer:
        stamps = [fit['firstSignal'], fit['lastOutcome']]
    else:
        stamps = [audit['trainingThrough'], audit['calibrationStart'], audit['calibrationThrough']]
        if audit['calibrationDays'] != continuation.CALIBRATION_DAYS:
            raise ValueError('Unexpected morning calibration length')
    if (audit['trainingDays'] < continuation.TRAIN_DAYS or any(d not in history for d in stamps)
            or not stamps[0] < stamps[1] <= stamps[-1]):
        raise ValueError('Invalid morning training or calibration boundary')


def _verify_schedules(schedules, dates, peer=False):
    for offset, schedule in zip(OFFSETS, schedules, strict=True):
        if type(schedule['offset']) is not int or schedule['offset'] != offset:
            raise ValueError('Expected all morning training offsets in order')
        start = scan.WARMUP - (-offset) % scan.REFRESH
        windows = ((i, cut) for i in range(start, len(dates) - 1, scan.REFRESH) for cut in CUTOFFS)
        for (i, cut), fit in zip(windows, schedule['fits'], strict=True):
            _check_fit(fit, dates, i, cut, peer)


def plan(report):
    """Include pre-warmup dates when the first scored date falls partway through a week."""
    dates = _dates(report)
    _verify_schedules(report['schedules'], dates)
    if 'peerRank' in report:
        _verify_schedules(report['peerRank']['schedules'], dates, peer=True)
    weeks, result = {}, []
    for i, day in enumerate(dates[:-1]):
        first = weeks.setdefault(date.fromisoformat(day).isocalendar()[:2], i)
        if i >= scan.WARMUP:
            offset = (first - scan.WARMUP) % scan.REFRESH
            result.append(dict(day=day, targetDay=dates[i + 1], asOf=dates[first], offset=offset))
    return result
