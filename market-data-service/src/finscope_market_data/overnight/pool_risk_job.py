"""Run the optional local model after normal preparation and keep its pre-decision output immutable."""
from datetime import datetime
import json
import logging

from finscope_market_data.overnight import (
    pool_adaptive, pool_environment, pool_fusion, pool_outcomes, pool_risk, pool_signals, pool_trial,
)

logger = logging.getLogger(__name__)


def job_key(day, slot):
    return f'{day}|PREWARM|{slot}|POOL_RISK'


def forecast(db, directories, scan, decision):
    slot = decision.strftime('%H:%M')
    day = str(decision.date())
    at = decision - pool_signals.LEAD
    current = pool_trial.read_window(scan, day, slot, at)
    if not current or current['origin'] != 'FORWARD':
        raise ValueError('原始名单未在风险实验取数前冻结')
    scans, _ = pool_outcomes.scans(db, at)
    history = [w for w in scans if w['cutoff'] == slot and w['day'] < day]
    earlier = [w for w in scans if w['cutoff'] == '14:30' and slot == '14:45']
    samples, contexts = pool_environment.inputs(db, history + earlier + [current], at)
    prices, sources = pool_outcomes.packages(history, directories, at)
    measured = [pool_outcomes.measure(w, prices, sources, at) for w in history]
    training = pool_risk.training_days(measured, samples, sources)
    result = pool_adaptive.predict(current, samples[day, slot], training, contexts)
    if result.get('adaptive', {}).get('status') == 'READY':
        issued = {}
        for previous in history:
            key = previous['day'], slot
            if previous['origin'] == 'FORWARD' and key in samples:
                saved = frozen(db, previous, samples[key], at, contexts.get(key))
                pool_fusion.remember(issued, previous, saved)
        pool_fusion.attach(current, result, training, issued)
    return result


def prepare(store, directories, scan, decision, clock):
    now = clock()
    if (not directories or not scan.get('poolTrial')
            or not 120 < (decision - now).total_seconds() <= pool_signals.LEAD.total_seconds()):
        return
    day, slot = str(decision.date()), decision.strftime('%H:%M')
    key = job_key(day, slot)
    job = None
    try:
        job = store.claim(key, now, {'signalDate': day, 'cutoff': slot, 'mode': 'TAIL_ENTRY', 'phase': 'PREWARM'})
        if not job:
            return
        with store.store.connect() as db:
            result = forecast(db, directories, scan, decision)
        finished = clock()
        if finished >= decision:
            store.finish(job, finished, status='MISSED', reason='涨跌风险计算超过截止时间')
            return
        store.finish(job, finished, status='COMPLETED', risk=result, checksum=pool_risk.digest(result))
    except Exception as error:
        logger.exception('Independent pool risk estimation failed for %s', key)
        if job:
            store.finish(job, clock(), status='FAILED', reason=type(error).__name__)


def frozen(db, window, sample, through, context=None):
    day, slot = window['day'], window['cutoff']
    key = job_key(day, slot)
    record = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
    if not record:
        return None
    try:
        job = json.loads(record[0])
        decision = datetime.fromisoformat(day + 'T' + slot)
        if (job['key'] != key or job['signalDate'] != day or job['cutoff'] != slot
                or job['mode'] != 'TAIL_ENTRY' or job['phase'] != 'PREWARM' or job['status'] != 'COMPLETED'
                or not pool_signals.input_time(window) <= datetime.fromisoformat(job['startedAt'])
                <= datetime.fromisoformat(job['finishedAt']) < decision
                or datetime.fromisoformat(job['finishedAt']) > through):
            return None
        value = job['risk']
        if job['checksum'] == pool_risk.digest(value) and pool_risk.compatible(value, window, sample):
            if 'adaptive' in value:
                try:
                    if not pool_adaptive.compatible(value, window, context):
                        value.pop('adaptive')
                except (KeyError, TypeError, ValueError, AttributeError):
                    logger.exception('Invalid frozen risk challenger for %s', key)
                    value.pop('adaptive')
            if 'fusion' in value:
                try:
                    if not pool_fusion.compatible(window, value):
                        value.pop('fusion')
                except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
                    logger.exception('Invalid frozen fusion for %s', key)
                    value.pop('fusion')
            return value
    except (KeyError, TypeError, ValueError, AttributeError):
        logger.exception('Invalid frozen pool risk job %s', key)
    return None
