"""Settle outstanding holdout observations on demand without fitting or reordering a replay."""
from datetime import date, datetime
import json

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import continuation_evidence, tail_calibration, tail_selection as model
from finscope_market_data.overnight import tail_selection_review as review
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.v2_evidence import read_panel


def holdout(daily):
    return [entry for entry in daily if 'selectionReview' in entry and review.segment(entry['day'], True) == 'HOLDOUT']


def fingerprint(entries):
    return digest([(e['day'], e['cutoff'], e['study']['selection'], e['selectionReview']) for e in entries])


def bind(selection, daily):
    entries = holdout(daily)
    pending = [next_session(date.fromisoformat(e['day'])) for e in entries
               if any(status in ('NOT_DUE', 'NOT_OBSERVED') for status in e['selectionReview']['issues'].values())]
    if pending and all(pending):
        selection['pendingHoldout'] = {'due': f'{min(pending)}T{model.TARGET}', 'fingerprint': fingerprint(entries)}


def refresh(store, directory, replay, through):
    """Only replace holdout statistics in this response. The archive and forward jobs stay untouched."""
    selection = replay['selection']
    pending = selection.get('pendingHoldout')
    if not pending or through <= datetime.fromisoformat(pending['due']):
        return
    original_time = datetime.fromisoformat(replay['through'])
    if original_time >= through:
        return
    path = directory / original_time.strftime('%Y%m%d-%H%M%S-%f.json')
    archive = json.loads(path.read_bytes())
    entries = holdout(archive['windows'])
    if (not entries or archive['summary']['through'] != replay['through']
            or archive['summary']['selection'] != selection or fingerprint(entries) != pending['fingerprint']):
        raise ValueError('Holdout archive does not match its published summary')

    keys = {(e['day'], e['cutoff']) for e in entries}
    if len(keys) != len(entries):
        raise ValueError('Duplicate holdout window')
    with store.connect() as db:
        db.execute('BEGIN')
        panel = read_panel(db, through, window_keys=keys)
        for entry in entries:
            key = entry['day'], entry['cutoff']
            rows = panel.get(key)
            if not model.matches(entry['study'], rows, key):
                raise ValueError('Holdout input identity changed')
            if entry['selectionReview'].get('calibration') and not tail_calibration.matches(
                    entry['study'].get('tailCalibration'), key, rows, entry['study']['costBps']):
                raise ValueError('Holdout calibration inputs changed')
            morning_id = entry['selectionReview'].get('morningId')
            if morning_id and (not continuation_evidence.morning_matches(entry['study'], key, entry['study']['costBps'])
                               or entry['study']['morningMove']['fingerprint'] != morning_id):
                raise ValueError('Holdout morning inputs changed')
            review.join_outcomes(db, entry['selectionReview'], rows, through)
        summary, _ = review.summarize(db, entries, through, replay=True)

    groups = {(g['cutoff'], g['costBps']): g for g in summary['groups']}
    updated = []
    for group in selection['groups']:
        if group['segment'] != 'HOLDOUT':
            updated.append(group)
            continue
        fresh = groups.pop((group['cutoff'], group['costBps']))
        updated.append({**fresh, 'settledThrough': through.isoformat()})
    if groups:
        raise ValueError('Unmatched holdout group')
    selection['groups'] = updated
