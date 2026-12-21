"""Bounded read-only extraction of automatic jobs, frozen forecasts and first observed labels."""
from collections import defaultdict
from datetime import date, datetime, timedelta
import json
from math import log1p
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight.direction_blend import experts
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.engine import TARGETS
from finscope_market_data.overnight.horizon_forecasts import projections
from finscope_market_data.overnight.source_comparison import on_time
from finscope_market_data.providers.baostock_actions import BaostockActionProvider

HISTORY_DAYS = 120
DIRECTION = 'DIRECTION'
FAMILIES = ('DAILY_MINUTE', 'JOINT', 'LOCAL')


def observations(candidates, results, cutoff):
    """Do not expose realized labels to scoring. Market breadth is local to this candidate cohort."""
    lookup = {c['instrumentCode']: c for c in candidates}
    rows = {}
    for result in results:
        direction = result.get('direction') or {}
        code = result['instrumentCode']
        if (result.get('evidenceKind') != 'FORWARD' or not result.get('reportId')
                or direction.get('target') != TARGET or code in rows):
            continue
        probability = number(direction.get('upProbability'))
        if probability is None or not 0 <= probability <= 1:
            continue
        item = lookup.get(code, {})
        amount = number(item.get('amount'))
        log_amount = log1p(amount) if amount and amount > 0 else None
        change = number(item.get('changePct'))
        daily = (result.get('dailyInputs') or {}).get('values') or {}
        forecasts = result.get('projections') or {}
        joint = result.get('joint') or {}
        features = [probability, int(direction.get('selectedModel') == 'PRIOR'), int(code.startswith('3')),
                    change, number(item.get('volumeRatio')), log_amount,
                    number(item.get('priorityScore')), number(joint.get('upProbability')),
                    number(joint.get('downsideProbability')), number(joint.get('lowerNetReturn')),
                    *[number(daily.get(k)) for k in ('relative_momentum_20', 'volatility_20', 'amount_ratio_20')],
                    *[number(forecasts.get(t, {}).get(f)) for t in TARGETS for f in FAMILIES]]
        rows[code] = {'code': code, 'reportId': result['reportId'], 'costBps': result.get('costBps'),
                      'scanChange': change, 'logAmount': log_amount,
                      'lane': item.get('selectionLane'), 'features': features, 'up': probability, 'forecasts': forecasts, 'cutoff': cutoff,
                      'priorOnly': direction.get('selectedModel') == 'PRIOR' or direction.get('assessmentStatus') == 'BASELINE_ONLY',
                      'experts': result['directionExperts'] if 'directionExperts' in result else experts(direction),
                      'downside': number(joint.get('downsideProbability'))}
    changes = [r['features'][3] for r in rows.values() if r['features'][3] is not None]
    breadth = fmean(c > 0 for c in changes) if changes else None
    mean = fmean(changes) if changes else None
    for row in rows.values():
        change = row['features'][3]
        relative = change - mean if change is not None else None
        row['features'].extend([breadth, mean, relative])
    return list(rows.values())


def first_labels(db, report, through, *, entry_prices=None):
    """Outcome refreshes append snapshots. Each label enters the study once, at its first publication."""
    target_day = report.get('targetDate')
    if not target_day:
        return {}
    labels = {}
    outcomes = db.execute('''SELECT observed_at, payload FROM overnight_outcome
        WHERE prediction_id=? AND observed_at>=? AND observed_at<? ORDER BY observed_at''',
        (report['id'], target_day, through.isoformat()))
    for stamp, raw in outcomes:
        outcome = json.loads(raw)
        direction = outcome.get('closeDirection') or {}
        if (direction.get('status') == 'SETTLED' and stamp >= target_day + 'T15:00'
                and type(direction.get('actualUp')) is bool):
            labels.setdefault(DIRECTION, (stamp, int(direction['actualUp'])))
        for item in outcome.get('targets', []):
            target, value = item['target'], number(item.get('actualNetReturn'))
            maturity = {'OPEN': '09:35', 'CLOSE': '15:00'}.get(target, target)
            if target in TARGETS and value is not None and stamp >= f'{target_day}T{maturity}':
                if target not in labels and entry_prices is not None:
                    entry_prices[target] = number(item.get('proxyEntryPrice'))
                labels.setdefault(target, (stamp, value))
        if len(labels) == len(TARGETS) + 1:
            break
    return labels


def archived_window(db, job, through):
    day, cutoff = job['signalDate'], job['cutoff']
    decision = datetime.fromisoformat(f'{day}T{cutoff}:00')
    holding = cutoff == '15:00'
    if not job.get('finishedAt') or job['finishedAt'] >= through.isoformat():
        return []
    if holding:
        if not job['key'].startswith(day + '|HOLDING|') or not day + 'T15:10' <= job['startedAt'] < day + 'T18:00':
            return []
    elif not on_time(job, decision, 'baseCompletedAt' if job.get('baseCompletedAt') else 'finishedAt'):
        return []
    results, labels, prices = [], {}, {}
    for result in job.get('results', []):
        if not result.get('reportId') or result.get('evidenceKind') != 'FORWARD':
            continue
        raw = db.execute('SELECT payload FROM overnight_prediction WHERE id=?', (result['reportId'],)).fetchone()
        if not raw:
            continue
        report = json.loads(raw[0])
        if (report.get('id') != result['reportId'] or report.get('signalDate') != day
                or report.get('cutoff') != cutoff or report.get('instrumentCode') != result['instrumentCode']
                or report.get('evidenceKind') != 'FORWARD' or report.get('mode') != job['mode']
                or (report.get('jointResearch') or {}).get('cohort') != 'AUTOMATIC'
                or report.get('targetDate') != str(next_session(decision.date()))
                or not decision.isoformat() <= report['generatedAt'] <= job['finishedAt']
                or (not holding and datetime.fromisoformat(report['generatedAt']) >= decision + timedelta(minutes=5))):
            continue
        results.append({**result, 'direction': report.get('closeDirection'), 'costBps': report['costBps'],
                        'directionExperts': experts(report.get('closeDirection') or {}),
                        'projections': projections(report), 'dailyInputs': report['jointResearch'].get('dailyInputs')})
        prices[report['id']] = {}
        labels[report['id']] = first_labels(db, report, through, entry_prices=prices[report['id']])
    return [{**row, 'day': day, 'availableAt': job['finishedAt'], 'labels': labels[row['reportId']],
             'entryPrices': prices[row['reportId']]}
            for row in observations(job.get('candidates', []), results, cutoff)]


def exit_action(db, code, day, through):
    """An overlapping clean snapshot cannot cancel an earlier, identified ex-date."""
    covered = None
    for stamp, raw in db.execute('''SELECT received_at, payload FROM overnight_action_verification
            WHERE code=? AND received_at>=? AND received_at<? ORDER BY received_at''',
            (code, day, through.isoformat())):
        try:
            row = json.loads(raw)
            if (not isinstance(row, dict) or row.get('status') != 'COVERED'
                    or row.get('source') != BaostockActionProvider.source or row.get('instrumentCode') != code
                    or row.get('receivedAt') != stamp):
                continue
            received = datetime.fromisoformat(stamp)
            first, last = row['fromDate'], row['throughDate']
            dates = row['exDates']
            if (received >= through or not first <= day <= last < str(received.date())
                    or not isinstance(dates, list)
                    or any(str(date.fromisoformat(d)) != d for d in [first, last, *dates])
                    or any(not first <= d <= last for d in dates)):
                continue
            if day in dates:
                return 'EX_DATE', stamp
            dividends = row.get('dividends', [])
            if isinstance(dividends, list) and all(isinstance(d, dict) and d.get('ex_date') in dates for d in dividends):
                covered = covered or stamp
        except (KeyError, TypeError, ValueError):
            # An unreadable archive cannot establish coverage or suppress a valid neighbouring record.
            continue
    return ('VERIFIED', covered) if covered else ('UNKNOWN', None)


def read_panel(db, through, cutoff=None, *, window_keys=None):
    rows = defaultdict(list)
    seen = set()
    start = str(through.date() - timedelta(days=HISTORY_DAYS))
    stop = str(through.date() + timedelta(days=1))
    if window_keys:
        # Explicitly frozen groups can outlive the rolling training history.
        start = min(day for day, _ in window_keys)
        end = date.fromisoformat(max(day for day, _ in window_keys))
        stop = min(stop, str(end + timedelta(days=1)))
    jobs = db.execute("""SELECT payload FROM overnight_automation_job
        WHERE key>=? AND key<? AND (key GLOB '????-??-??|TAIL|*' OR key GLOB '????-??-??|HOLDING|*')
        AND json_extract(payload,'$.phase')='PREDICT' ORDER BY json_extract(payload,'$.startedAt'), key""",
        (start, stop))
    for (raw,) in jobs:
        job = json.loads(raw)
        if cutoff and job.get('cutoff') != cutoff:
            continue
        if window_keys is not None and (job.get('signalDate'), job.get('cutoff')) not in window_keys:
            continue
        for row in archived_window(db, job, through):
            identity = row['day'], row['cutoff'], row['code']
            if identity not in seen:
                rows[identity[:2]].append(row)
                seen.add(identity)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_action_verification'").fetchone():
        for (day, _), group in rows.items():
            exit_day = next_session(date.fromisoformat(day))
            if not exit_day:
                continue
            for row in group:
                status, stamp = exit_action(db, row['code'], str(exit_day), through)
                if stamp:
                    row['actionCoverageAt'] = stamp
                if status == 'EX_DATE':
                    row['actionKnownAt'] = stamp
    return dict(rows)
