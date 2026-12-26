"""Decision-time evidence for the market comparison. No quote fetches or result joins."""
from datetime import date, datetime, timedelta
from hashlib import sha256
import json

from finscope_market_data.discovery.daily_matrix import local, number
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import daily_inputs, morning_market_shift as shift
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.scanner import MAX_QUOTE_AGE
from finscope_market_data.overnight.tail_selection import CUTOFFS
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.tdx_package import TdxDailyPackageService

LIVE_SOURCES = ('TENCENT_LIVE', 'EASTMONEY_LIVE')


def _days(signal):
    cursor = date.fromisoformat(signal)
    result = [signal]
    for _ in range(shift.HISTORY):
        cursor = previous_session(cursor)
        if cursor is None:
            raise ValueError('Unverified morning scan calendar')
        result.append(str(cursor))
    return result[::-1]


def _scan(db, day, start, cut):
    key = f'{day}|SCAN|{cut}'
    record = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
    if not record:
        return None
    job = json.loads(record[0])
    if job['status'] != 'COMPLETED':
        return None
    began = datetime.fromisoformat(job['startedAt'])
    stamp = datetime.fromisoformat(job['snapshotAt'])
    if (job['key'] != key or job['mode'] != 'TAIL_ENTRY' or job['phase'] != 'DISCOVER'
            or job['signalDate'] != day or job['cutoff'] != cut or job['finishedAt'] != job['snapshotAt']
            or job['sourceCode'] not in LIVE_SOURCES
            or not datetime.fromisoformat(f'{day}T{start}') <= began <= stamp < datetime.fromisoformat(f'{day}T{cut}')):
        raise ValueError('Invalid morning scan window')
    rows = job['observations']
    if any(number(row['amount']) is None or row['amount'] < 0 for row in rows):
        raise ValueError('Invalid scan amount')
    oldest = stamp - timedelta(seconds=MAX_QUOTE_AGE)
    if any(not oldest <= datetime.fromisoformat(r['quoteAt']) <= stamp for r in rows):
        raise ValueError('Invalid morning scan quote time')
    value = shift.turnover(rows)
    return dict(source=job['sourceCode'], snapshotAt=job['snapshotAt'], count=len(rows),
                observationsId=digest(rows), median=value)


def _daily(directories, previous, signal):
    # Even though both lists are joined later, the package must predate the first decision.
    cutoff = datetime.fromisoformat(f'{signal}T{CUTOFFS[0]}')
    item = daily_inputs.package_files(directories, previous, previous, cutoff).get(previous)
    if not item:
        return None
    path, stamp = item
    if stamp > int(local(cutoff).timestamp()) * 1_000_000_000:
        return None
    raw = path.read_bytes()
    if path.stat().st_mtime_ns != stamp:
        raise ValueError('Daily package changed during capture')
    day = date.fromisoformat(previous)
    rows = TdxDailyPackageService.parse_research_session(raw, day)
    return dict(day=previous, revision=stamp, packageId=sha256(raw).hexdigest(), breadth=shift.breadth(rows))


def capture(db, signal, directories, slots):
    days = _days(signal)
    scans, gaps = {}, []
    for start, cut in slots:
        scans[cut] = []
        for day in days:
            try:
                entry = _scan(db, day, start, cut)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                entry = None
            if not entry or entry['median'] is None:
                gaps.append(f'{day}|SCAN|{cut}')
            scans[cut].append(entry)
    try:
        daily = _daily(directories, days[-2], signal)
    except (OSError, ProviderError, ValueError, OverflowError):
        daily = None
    if not daily or daily['breadth'] is None:
        gaps.append(f'{days[-2]}|DAILY')
    return dict(days=days, scans=scans, daily=daily, gaps=gaps)


def values(context, signal):
    """Recompute the two percentiles from frozen per-scan inputs, never from a newer file."""
    days = _days(signal)
    if context['days'] != days or set(context['scans']) != set(CUTOFFS):
        raise ValueError('Wrong morning market history')
    activity, gaps = {}, []
    for cut in CUTOFFS:
        medians = []
        for day, item in zip(days, context['scans'][cut], strict=True):
            if item is not None:
                stamp = datetime.fromisoformat(item['snapshotAt'])
                if (str(stamp.date()) != day or stamp >= datetime.fromisoformat(f'{day}T{cut}')
                        or item['source'] not in LIVE_SOURCES or not item['observationsId']):
                    raise ValueError('Invalid stored scan')
            value = item['median'] if item else None
            if value is None:
                gaps.append(f'{day}|SCAN|{cut}')
            elif item['count'] < shift.MIN_QUOTES or number(value) is None or value <= 0:
                raise ValueError('Invalid stored turnover')
            medians.append(value)
        activity[cut] = shift.activity(medians[:-1], medians[-1])
    daily = context['daily']
    if daily is not None:
        first = local(datetime.fromisoformat(f'{signal}T{CUTOFFS[0]}'))
        if (daily['day'] != days[-2] or daily['revision'] > int(first.timestamp()) * 1_000_000_000
                or not daily['packageId']):
            raise ValueError('Invalid previous market package')
    breadth = daily['breadth'] if daily else None
    if breadth is None:
        gaps.append(f'{days[-2]}|DAILY')
    elif number(breadth) is None or not 0 <= breadth <= 1:
        raise ValueError('Invalid stored breadth')
    if context['gaps'] != gaps:
        raise ValueError('Inconsistent morning market coverage')
    return breadth, activity
