"""Freeze a same-cutoff probability comparison for the next opening half-hour."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
import logging
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.forecast.trading_calendar import next_session, previous_session
from finscope_market_data.overnight import morning_price_marks, opening_quota
from finscope_market_data.overnight.opening_transfer_metrics import selection_effect
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS, MIN_PEERS, TARGET

VERSION = 'overnight-morning-pool-v1'
logger = logging.getLogger(__name__)


def probabilities(values):
    """Shrink within-list dispersion while preserving the level and ordering of the issued list."""
    if not values or any(number(p) is None or not 0 <= p <= 1 for p in values):
        raise ValueError('Invalid morning probability')
    if len(values) < MIN_PEERS or max(values) == min(values):
        return list(values)
    center = fmean(values)
    return [(p + 2 * center) / 3 for p in values]


def freeze(morning):
    """Only the already-issued probabilities enter the trial. Never read prices or settlements."""
    rows = morning['rows']
    if (morning['target'] != TARGET or morning['asOf'][11:16] not in CUTOFFS
            or len({r['code'] for r in rows}) != len(rows) or len({r['reportId'] for r in rows}) != len(rows)):
        raise ValueError('Invalid morning pool cohort')
    trial = probabilities([r['probability'] for r in rows])
    value = {'version': VERSION, 'morningId': morning['fingerprint'], 'asOf': morning['asOf'], 'target': TARGET,
             'rows': [{'code': row['code'], 'reportId': row['reportId'], 'probability': p}
                      for row, p in zip(rows, trial, strict=True)]}
    return {**value, 'fingerprint': digest(value)}


def matches(study):
    """Call after validating the original morning forecast, its time and the calibration input."""
    try:
        value = study.get('morningPool')
        return (study.get('origin') == 'FORWARD' and isinstance(value, dict)
                and value == freeze(study['morningMove'])
                and value['fingerprint'] == digest({k: v for k, v in value.items() if k != 'fingerprint'}))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


def price_cohorts(db, requested):
    """Use the same independently validated tail forecasts for scheduling and for freezing prices."""
    signal = previous_session(requested.date())
    if not signal or next_session(signal) != requested.date():
        return {}
    cohorts = {}
    for cut in CUTOFFS:
        key = f'{signal}|TAIL|{cut}'
        raw = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
        if not raw:
            continue
        try:
            job = json.loads(raw[0])
            study = job.get('shadowStudy') or {}
            if study.get('morningPriceVersion') != morning_price_marks.VERSION or not matches(study):
                continue
            decision = datetime.fromisoformat(f'{signal}T{cut}')
            computed = datetime.fromisoformat(study['computedAt'])
            pool = study['morningPool']
            morning = study['morningMove']
            if (job['key'] == key and job['mode'] == 'TAIL_ENTRY' and job['signalDate'] == str(signal)
                    and job['cutoff'] == cut and datetime.fromisoformat(pool['asOf']) == decision
                    and decision <= computed < decision + timedelta(minutes=5)
                    and computed <= datetime.fromisoformat(job['finishedAt']) < requested
                    and morning['fingerprint'] == digest({k: v for k, v in morning.items() if k != 'fingerprint'})
                    and all(isinstance(row[k], str) and row[k] for row in pool['rows'] for k in ('code', 'reportId'))):
                cohorts[cut] = pool
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            logger.warning('Invalid tail price cohort for %s', key, exc_info=True)
    return cohorts


def _record(issued, row, cutoff, window, trial):
    result = {'code': issued['code'], 'cutoff': cutoff, 'base': issued['probability'], 'trial': trial}
    if row is None:
        result['status'] = 'OUTSIDE_ORIGINAL'
    elif row['actual'] is None or row['actualOpen'] is None:
        result['status'] = 'MISSING'
    elif row['code'] in window.get('uncheckedActions', []):
        result['status'] = 'UNCHECKED'
    else:
        result.update(status='PAIRED', up=row['actual'] > row['actualOpen'])
    return result


def _measure(rows, field):
    return {'called': sum(r[field] > .5 for r in rows),
            'correct': sum((r[field] > .5) == r['up'] for r in rows),
            'hits': sum(r[field] > .5 and r['up'] for r in rows),
            'falseCalls': sum(r[field] > .5 and not r['up'] for r in rows),
            'brier': fmean((r[field] - r['up']) ** 2 for r in rows) if rows else None}


def _day(day, rows):
    settled = [r for r in rows if r['status'] == 'PAIRED']
    changes = [r for r in rows if (r['base'] > .5) != (r['trial'] > .5)]
    return {'day': day, 'forecasts': len(rows), 'samples': len(settled), 'up': sum(r['up'] for r in settled),
            'outsideOriginal': sum(r['status'] == 'OUTSIDE_ORIGINAL' for r in rows),
            'missing': sum(r['status'] == 'MISSING' for r in rows),
            'unchecked': sum(r['status'] == 'UNCHECKED' for r in rows),
            'base': _measure(settled, 'base'), 'trial': _measure(settled, 'trial'), 'changes': changes}


def _aggregate(days, field):
    result = {k: sum(day[field][k] for day in days) for k in ('called', 'correct', 'hits', 'falseCalls')}
    valid = [day for day in days if day['samples']]
    if valid:
        result.update(brier=fmean(day[field]['brier'] for day in valid),
                      dailyAccuracy=fmean(day[field]['correct'] / day['samples'] for day in valid))
    return result


def daily_effect(days):
    """Keep all comparisons from the same signal day together in the block interval."""
    def counts(day, field):
        values = day[field]
        return dict(samples=day['samples'], up=day['up'], correct=values['correct'],
                    hits=values['hits'], falseAlarms=values['falseCalls'])

    return selection_effect((d['day'], counts(d, 'base'), counts(d, 'trial')) for d in days if d['samples'])


def _attribution(days, selected):
    """Explain scored gains separately from reordering the complete, pre-settlement list."""
    batches = defaultdict(list)
    for (day, code), row in sorted(selected.items()):
        # A missing later trial must void that day's quota comparison, even when the
        # earlier trial was valid. A missing outcome still occupies its original slot.
        item = {'code': code}
        if row is not None:
            item.update(base=row['base'], trial=row['trial'],
                        rise=float(row['up']) if row['status'] == 'PAIRED' else None)
        batches[day].append(item)
    quota = opening_quota.compare(batches.items(), base='base', trial='trial', target='rise')
    return {'selectionEffect': daily_effect(days), 'fixedQuota': quota}


def comparison(selected):
    grouped = defaultdict(list)
    for (day, _), row in sorted(selected.items()):
        if row is not None:
            grouped[day].append(row)
    days = [_day(day, rows) for day, rows in grouped.items()]
    paired = [day for day in days if day['samples']]
    result = {k: sum(day[k] for day in days)
              for k in ('forecasts', 'samples', 'up', 'missing', 'unchecked', 'outsideOriginal')}
    changes = [r for day in days for r in day['changes']]
    scored = [r for r in changes if r['status'] == 'PAIRED']
    gains = [d['trial']['correct'] - d['base']['correct'] for d in paired]
    result.update(_attribution(paired, selected))
    result.update(days=len(paired), history=days, base=_aggregate(days, 'base'), trial=_aggregate(days, 'trial'),
                  fixed=sum((r['trial'] > .5) == r['up'] for r in scored),
                  broken=sum((r['trial'] > .5) != r['up'] for r in scored),
                  unscoredChanges=len(changes) - len(scored))
    if len(gains) > 1:
        result['gainWithoutBest'] = sum(gains) - max(gains)
    return result


def records(entry, probabilities_by_report):
    """Keep every issued name, including those outside the verified original-list intersection."""
    window = entry['selectionReview']
    paired = {(r['code'], r['reportId']): r for r in window['calibration'] if 'morning' in r}
    for issued in entry['study']['morningMove']['rows']:
        key = entry['day'], issued['code']
        identity = issued['code'], issued['reportId']
        p = probabilities_by_report.get(identity)
        yield key, _record(issued, paired.get(identity), entry['cutoff'], window, p) if p is not None else None


def _review(cost, entries, db, through):
    # First choose the last issued forecast for each code, even if its outcome or trial is missing.
    # An earlier successful observation must never fill a later gap.
    selected = {}
    parents = {}
    by_cut = {cut: {} for cut in CUTOFFS}
    errors = 0
    for entry in sorted(entries, key=lambda e: (e['day'], e['cutoff'])):
        study, window, cutoff = entry['study'], entry['selectionReview'], entry['cutoff']
        verified = matches(study) and study['morningPool']['morningId'] == window['morningId']
        trial = {}
        if verified:
            trial = {(r['code'], r['reportId']): r['probability'] for r in study['morningPool']['rows']}
        elif 'morningPool' in study or study.get('morningPoolError'):
            errors += 1
        parent = None
        if verified and study.get('morningPriceVersion') == morning_price_marks.VERSION:
            parent = study['morningPool']['fingerprint']
        for key, record in records(entry, trial):
            selected[key] = by_cut[cutoff][key] = record
            parents[key] = parent
    result = {'version': VERSION, 'costBps': cost, 'errors': errors, **comparison(selected),
              'cutoffs': {k: comparison(v) for k, v in by_cut.items()}}
    if db is not None and through is not None:
        prices = morning_price_marks.review(db, through, selected, parents)
        if prices:
            result['priceCheck'] = prices
    return result


def review(daily, *, db=None, through=None):
    """The normal review has already matched the parent and joined the first equal-entry settlements."""
    batches = defaultdict(list)
    for entry in daily:
        window = entry.get('selectionReview') or {}
        if (entry['cutoff'] in CUTOFFS and window.get('morningId')
                and entry['study'].get('origin') == 'FORWARD'):
            batches[window['costBps']].append(entry)
    return [_review(cost, entries, db, through) for cost, entries in sorted(batches.items())
            if any('morningPool' in e['study'] or e['study'].get('morningPoolError') for e in entries)]
