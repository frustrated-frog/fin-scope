"""Read only observed scan rosters and the two published TDX closes for each session."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
import hashlib
import json
import logging

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight.daily_inputs import package_files
from finscope_market_data.overnight.pool_trial import passes_strength, read_window
from finscope_market_data.overnight.v2_evidence import HISTORY_DAYS
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.tdx_package import TdxDailyPackageService

logger = logging.getLogger(__name__)


def scans(db, through):
    """Do not infer an empty scan or a missed stock from a prediction job."""
    windows, skipped = [], Counter()
    period = (str(through.date() - timedelta(days=HISTORY_DAYS)), str(through.date() + timedelta(days=1)))
    missed = db.execute("""SELECT count(*) FROM overnight_automation_job job
        WHERE key>=? AND key<? AND key GLOB '????-??-??|TAIL|14:*'
        AND json_extract(payload, '$.status')='MISSED' AND json_extract(payload, '$.finishedAt')<=?
        AND NOT EXISTS (SELECT 1 FROM overnight_automation_job s WHERE s.key=replace(job.key,'|TAIL|','|SCAN|'))""",
        (*period, through.isoformat())).fetchone()[0]
    if missed:
        skipped['NO_SCAN'] = missed
    rows = db.execute("""SELECT key, payload FROM overnight_automation_job
        WHERE key>=? AND key<? AND key GLOB '????-??-??|SCAN|14:*' ORDER BY key""", period)
    for key, raw in rows:
        day, _, slot = key.split('|', 2)
        if slot not in ('14:30', '14:45') or f'{day}T{slot}' > through.isoformat():
            continue
        try:
            job = json.loads(raw)
            if job.get('status') != 'COMPLETED':
                skipped['INCOMPLETE'] += 1
                continue
            window = read_window(job, day, slot, through)
            if not window:
                skipped['INVALID'] += 1
                continue
            target = next_session(date.fromisoformat(day))
            window['target'] = str(target) if target else None
            windows.append(window)
        except (KeyError, ValueError, TypeError, AttributeError):
            logger.exception('Invalid candidate scan %s', key)
            skipped['INVALID'] += 1
    return windows, dict(skipped)


@lru_cache(maxsize=96)
def read_closes(path, revision, codes):
    """Cache only the required securities. A replacement package invalidates its old labels."""
    data = path.read_bytes()
    if path.stat().st_mtime_ns != revision:
        raise OSError('行情包读取期间发生更新')
    wanted = set(codes)
    records = TdxDailyPackageService.parse(data, date.fromisoformat(path.stem), a_shares_only=True)
    prices = {}
    for row in records:
        code = f'{row.symbol.code}.{row.symbol.market.value}'
        if code in wanted and row.volume > 0 and row.amount > 0:
            prices[code] = (round(row.close * 100), round(row.previous_close * 100))
    return prices, hashlib.sha256(data).hexdigest()


def packages(windows, directories, through):
    requested = defaultdict(set)
    for window in windows:
        if window['target'] and window['target'] + 'T15:00:00' <= through.isoformat():
            for day in (window['day'], window['target']):
                requested[day].update(window['rows'])
    if not requested:
        return {}, {}
    files = package_files(directories, min(requested), max(requested), through)
    prices, sources = {}, {}
    for day, codes in sorted(requested.items()):
        if day not in files:
            sources[day] = {'status': 'NO_PACKAGE'}
            continue
        path, revision = files[day]
        try:
            prices[day], digest = read_closes(path, revision, tuple(sorted(codes)))
            sources[day] = {'status': 'AVAILABLE', 'sha256': digest, 'revision': revision}
        except (OSError, ProviderError):
            logger.exception('Cannot verify the daily package on %s', day)
            sources[day] = {'status': 'INVALID_PACKAGE'}
    return prices, sources


def outcome(code, first, second):
    if code not in first or code not in second:
        return {'missing': 'NO_TRADE'}
    before, after = first[code][0], second[code][0]
    if before <= 0 or after <= 0 or second[code][1] != before:
        return {'missing': 'REFERENCE_CHANGED'}
    return {'close': before / 100, 'nextClose': after / 100, 'return': (after - before) / before}


def measure(window, prices, sources, through):
    day, target = window['day'], window['target']
    unavailable = None
    if not target:
        unavailable = 'NO_CALENDAR'
    elif target + 'T15:00:00' > through.isoformat():
        unavailable = 'PENDING'
    else:
        for stamp in (day, target):
            if stamp not in prices:
                unavailable = sources[stamp]['status']
                break
    alternate = set(window['trial']['alternate'])
    records = []
    for code, row in window['rows'].items():
        value = {'missing': unavailable} if unavailable else outcome(code, prices[day], prices[target])
        records.append({'code': code, 'name': row.get('instrumentName') or code,
                        'selected': row['selected'], 'alternate': code in alternate,
                        'eligible': row.get('broadEligible'), 'reasons': row['rejectionReasons'],
                        'qualified': passes_strength(row, window['source']),
                        'ruleReasons': row['ruleRejectionReasons'], 'quoteAt': row['quoteAt'],
                        'amount': row['amount'], 'changePct': row['changePct'], **value})
    return {**window, 'rows': records}
