"""Seal a separate, research-only comparison after the close and before the next auction."""
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from finscope_market_data.discovery.daily_matrix import local, number
from finscope_market_data.forecast.trading_calendar import next_session, previous_session
from finscope_market_data.overnight import continuation_evidence, direction_dataset, engine
from finscope_market_data.overnight import morning_intraday_rank as rank, morning_pool
from finscope_market_data.overnight import morning_price_marks, source_comparison, tail_calibration, v2_ranking
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS, TARGET

VERSION = 'overnight-morning-postclose-v1'
DIRECTORY = 'overnight-morning-observations'


def location(database, signal):
    return Path(database).parent / DIRECTORY / str(signal) / 'forecast.json'


def window(signal):
    target = next_session(signal)
    if not target or previous_session(target) != signal:
        raise ValueError('Expected two consecutive verified trading days')
    return datetime.combine(signal, time(15)), datetime.combine(target, time(9, 15))


def _issued(job, decision):
    study = job['shadowStudy']
    calibration, morning = study['tailCalibration'], study['morningMove']
    cost = number(study['costBps'])
    computed = datetime.fromisoformat(study['computedAt'])
    key = job['signalDate'], job['cutoff']
    if (cost is None or cost < 0 or job['status'] not in ('COMPLETED', 'PARTIAL')
            or not source_comparison.on_time(job, decision)
            or not decision <= datetime.fromisoformat(job['startedAt']) <= computed
            or not computed <= datetime.fromisoformat(job['finishedAt']) < decision + timedelta(minutes=5)
            or study['origin'] != 'FORWARD' or study['version'] != v2_ranking.VERSION
            or study['asOf'] != decision.isoformat() or calibration['version'] != tail_calibration.VERSION
            or calibration['costBps'] != cost or datetime.fromisoformat(calibration['through']) >= decision
            or calibration['fingerprint'] != digest({k: v for k, v in calibration.items() if k != 'fingerprint'})
            or not continuation_evidence.morning_matches(study, key, cost)):
        raise ValueError('Unverified original morning forecast')
    pool = morning_pool.freeze(morning)
    reports = {(r['instrumentCode'], r.get('reportId')) for r in job['results']
               if r.get('costBps') == cost and r.get('evidenceKind') == 'FORWARD'}
    issued = {}
    for row, trial in zip(morning['rows'], pool['rows'], strict=True):
        code, report = row['code'], row['reportId']
        if not code or not report or (code, report) not in reports:
            raise ValueError('Missing original tail report')
        issued[code] = dict(code=code, reportId=report, cutoff=job['cutoff'],
                            base=row['probability'], pooled=trial['probability'])
    return cost, issued


def _source(db, signal):
    # Do not let the caller choose a preferable cutoff, cost or subset of the published names.
    latest, windows = {}, {}
    cost = None
    for cut in CUTOFFS:
        key = f'{signal}|TAIL|{cut}'
        record = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
        if not record:
            windows[cut] = dict(status='ABSENT')
            continue
        job = json.loads(record[0])
        if (job['key'] != key or job['signalDate'] != str(signal) or job['cutoff'] != cut
                or job['mode'] != 'TAIL_ENTRY' or job['phase'] != 'PREDICT' or job['status'] == 'RUNNING'):
            raise ValueError('Invalid tail evidence')
        study = job.get('shadowStudy') or {}
        windows[cut] = dict(status=job['status'], jobId=digest(job), forecasts=0)
        if 'morningMove' not in study:
            continue
        charge, rows = _issued(job, datetime.fromisoformat(f'{signal}T{cut}'))
        if cost is not None and charge != cost:
            raise ValueError('Cannot pool different forecast costs')
        cost = charge
        windows[cut].update(forecasts=len(rows), computedAt=study['computedAt'],
                            morningId=study['morningMove']['fingerprint'])
        latest.update(rows)
    if not latest or len({r['reportId'] for r in latest.values()}) != len(latest):
        raise ValueError('No unique published morning list')
    return dict(costBps=cost, windows=windows), latest


def _history(signal):
    days = [signal]
    while len(days) < rank.SESSIONS:
        day = previous_session(days[-1])
        if day is None:
            raise ValueError('Unverified morning lookback calendar')
        days.append(day)
    return days[::-1]


def _profile(db, row, cost, dates, target, window):
    # Only the offline reader needs the panel. Its scan runner imports the live automation schedule.
    from finscope_market_data.overnight.morning_scan_panel import opening_move

    decision = datetime.fromisoformat(f"{dates[-1]}T{row['cutoff']}")
    record = db.execute('SELECT generated_at,payload,inputs FROM overnight_prediction WHERE id=?',
                        (row['reportId'],)).fetchone()
    if not record or not record[2]:
        raise ValueError('Missing archived tail inputs')
    generated, report, values = record[0], json.loads(record[1]), json.loads(record[2])
    if (not isinstance(values, list) or report['generatedAt'] != generated or report['targetDate'] != str(target)
            or datetime.fromisoformat(generated) > datetime.fromisoformat(window['computedAt'])
            or not values or values[-1]['ended_at'] != decision.isoformat()
            or any(a['ended_at'] >= b['ended_at'] for a, b in zip(values, values[1:]))
            or report['inputFingerprint'] != engine.input_fingerprint(values)):
        raise ValueError('Inconsistent archived tail input')
    bars = [MinuteBar.model_validate(v) for v in values if v['ended_at'] >= str(dates[0])]
    grouped = engine.group_bars(bars)
    if (sum(len(day) for day in grouped.values()) != len(bars)
            or any(b.ended_at.second or b.ended_at.microsecond or b.ended_at.tzinfo for b in bars)):
        raise ValueError('Ambiguous archived minute timestamps')
    x = direction_dataset.direction_features(grouped, dates[-1], row['cutoff'], row['code'])
    if x is None or continuation_evidence.vector(db, decision, row, cost) != x:
        raise ValueError('Cannot reproduce original tail features')
    moves = [opening_move(grouped.get(d, {})) for d in dates]
    profile = rank.profile(x, moves)
    return dict(inputsId=report['inputFingerprint'], observations=sum(v is not None for v in moves),
                profile=list(profile) if profile is not None else None)


def _document(signal, stamp, source, issued, profiles):
    probabilities = {c: r['base'] for c, r in issued.items()}
    ranked = rank.redistribute(probabilities, {c: p['profile'] for c, p in profiles.items()})
    rows = [{**issued[c], **profiles[c], 'ranked': ranked[c]} for c in sorted(issued)]
    value = dict(version=VERSION, origin='POST_CLOSE', eligible=False, signalDate=str(signal),
                 targetDate=str(next_session(signal)), target=TARGET, sealedAt=stamp.isoformat(),
                 primary=morning_pool.VERSION, secondary=rank.VERSION, settlement=morning_price_marks.VERSION,
                 threshold=.5, **source, rows=rows)
    return {**value, 'fingerprint': digest(value)}


def prepare(db, signal, clock):
    start, end = window(signal)
    began = clock()
    if not start <= began < end:
        raise ValueError('Outside post-close registration window')
    source, issued = _source(db, signal)
    dates = _history(signal)
    profiles = {c: _profile(db, row, source['costBps'], dates, end.date(), source['windows'][row['cutoff']])
                for c, row in issued.items()}
    stamp = clock()
    if not began <= stamp < end:
        raise ValueError('Registration expired before sealing')
    return _document(signal, stamp, source, issued, profiles)


def save(database, value, clock):
    signal = date.fromisoformat(value['signalDate'])
    path = location(database, signal)
    start, end = window(signal)
    sealed = datetime.fromisoformat(value['sealedAt'])
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / path.name
        staged.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
        if not start <= sealed <= clock() < end:
            raise ValueError('Registration expired before publication')
        os.link(staged, path)
    return path


def load(db, database, signal, through, *, verify_inputs=True):
    """Check the actual file and both source jobs. Settlement does not reread years of input bars per quote."""
    path = location(database, signal)
    start, end = window(signal)
    before = path.stat()
    value = json.loads(path.read_bytes())
    stamp = datetime.fromisoformat(value['sealedAt'])
    after = path.stat()
    earliest = int(local(start).timestamp()) * 1_000_000_000
    latest = int(local(min(end, through)).timestamp() * 1_000_000_000)
    if (after.st_ino != before.st_ino or after.st_mtime_ns != before.st_mtime_ns
            or not start <= stamp < min(end, through) or not earliest <= before.st_mtime_ns < latest):
        raise ValueError('Unavailable post-close registration')
    source, issued = _source(db, signal)
    profiles = {r['code']: {k: r[k] for k in ('profile', 'observations', 'inputsId')} for r in value['rows']}
    if verify_inputs:
        dates = _history(signal)
        for code, row in issued.items():
            expected = _profile(db, row, source['costBps'], dates, end.date(), source['windows'][row['cutoff']])
            if profiles[code] != expected:
                raise ValueError('Changed post-close input')
    if digest(value) != digest(_document(signal, stamp, source, issued, profiles)):
        raise ValueError('Invalid post-close comparison')
    return value
