"""Account for every observed stock once, using the original job's decision-time probabilities."""
from collections import Counter
from datetime import datetime
import json
import logging

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.source_comparison import on_time

logger = logging.getLogger(__name__)


def scores(db, window, through):
    day, cutoff = window['day'], window['cutoff']
    key = f'{day}|TAIL|{cutoff}'
    raw = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
    if not raw:
        return {}, 'NO_JOB'
    job = json.loads(raw[0])
    decision = datetime.fromisoformat(f'{day}T{cutoff}')
    stamp = 'baseCompletedAt' if job.get('baseCompletedAt') else 'finishedAt'
    if (job.get('phase') != 'PREDICT' or job.get('mode') != 'TAIL_ENTRY'
            or job.get('status') not in ('COMPLETED', 'PARTIAL', 'NO_PREDICTION')
            or not job.get('finishedAt') or datetime.fromisoformat(job['finishedAt']) > through
            or not on_time(job, decision, stamp) or job[stamp] > job['finishedAt']):
        return {}, 'UNAVAILABLE'
    names = window['trial']['base']
    codes = [r['instrumentCode'] for r in job['results']]
    if (job['key'] != key or window['snapshotAt'] != job['snapshotAt']
            or sorted(names) != sorted(codes) or [c['instrumentCode'] for c in job['candidates']] != names):
        return {}, 'MISMATCH'
    ranked = {}
    for item in job['results']:
        d = item.get('direction') or {}
        value = number(d.get('upProbability'))
        if (item.get('evidenceKind') == 'FORWARD' and item.get('reportId') and d.get('target') == TARGET
                and d.get('selectedModel') != 'PRIOR' and d.get('assessmentStatus') != 'BASELINE_ONLY'
                and value is not None and 0 <= value <= 1):
            ranked[item['instrumentCode']] = value
    return ranked, 'SCORED' if ranked else 'NO_SCORE'


def attach(db, windows, through):
    for window in windows:
        try:
            values, status = scores(db, window, through)
        except (ValueError, TypeError, KeyError, AttributeError):
            logger.exception('Invalid ranking evidence for %s %s', window['day'], window['cutoff'])
            values, status = {}, 'MISMATCH'
        order = sorted(values, key=lambda code: (-values[code], code))
        window['ranking'] = {'status': status, 'scores': values, 'order': order}


def buckets(window, k):
    order = window['ranking']['order']
    groups = {'rejected': [], 'outside': [], 'unscored': [], 'lower': [], 'top': []}
    for row in window['rows']:
        code = row['code']
        if not row['selected']:
            stage = 'outside' if row['qualified'] else 'rejected'
        elif code not in order:
            stage = 'unscored'
        else:
            stage = 'top' if code in order[:k] else 'lower'
        groups[stage].append(row)
    return groups


def summarize(windows, counts):
    """Descriptive counts include missing scores. Rank lift uses only fully priced, scored slates."""
    result = {'statusCounts': dict(Counter(w['ranking']['status'] for w in windows)), 'limits': []}
    for k in (3, 6):
        if k > len(windows[0]['trial']['base']):
            continue
        parts = [buckets(w, k) for w in windows]
        stages = {key: counts([r for group in parts for r in group[key]]) for key in parts[0]}
        complete = [group for group in parts if not group['unscored'] and group['lower']
                    and all('return' in r for r in group['top'] + group['lower'])]
        gaps = [counts(group['top'])['mean'] - counts(group['top'] + group['lower'])['mean']
                for group in complete]
        result['limits'].append({'k': k, 'stages': stages, 'paired': len(gaps),
                                 'wins': sum(d > 1e-12 for d in gaps),
                                 'lift': sum(gaps) / len(gaps) if gaps else None,
                                 'withoutBest': (sum(gaps) - max(gaps)) / (len(gaps) - 1) if len(gaps) > 1 else None})
    return result
