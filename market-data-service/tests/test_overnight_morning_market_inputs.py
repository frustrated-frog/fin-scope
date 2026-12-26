from contextlib import closing
from copy import deepcopy
from datetime import date, datetime
from hashlib import sha256
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.overnight import morning_market_inputs as inputs
from finscope_market_data.overnight.automation import SLOTS

SIGNAL = '2026-10-12'
DAYS = ['2026-09-28', '2026-09-29', '2026-09-30', '2026-10-08', '2026-10-09', SIGNAL]


def scan(day, start, cut, amount):
    when = f'{day}T{start}:00'
    observations = [dict(instrumentCode=f'600{i:03}.SH', amount=amount + i, quoteAt=when, selected=i < 6)
                    for i in range(20)]
    return dict(key=f'{day}|SCAN|{cut}', signalDate=day, phase='DISCOVER', mode='TAIL_ENTRY', cutoff=cut,
                sourceCode='EASTMONEY_LIVE', startedAt=when, finishedAt=when, snapshotAt=when, status='COMPLETED',
                observations=observations)


def fill(db, days=DAYS):
    for i, day in enumerate(days):
        for start, cut in SLOTS:
            row = scan(day, start, cut, (i + 1 if cut == '14:30' else 10 - i) * 100)
            db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (row['key'], json.dumps(row)))


def stocks(up=12):
    return [SimpleNamespace(symbol=SimpleNamespace(market=SimpleNamespace(value='SH'), code=f'600{i:03}'),
                            open=10., previous_close=10., close=11. if i < up else 10., name='样本',
                            volume=1., is_a_share=True) for i in range(20)]


def dated(path, when):
    stamp = local(datetime.fromisoformat(when)).timestamp()
    os.utime(path, (stamp, stamp))


@pytest.fixture
def source():
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE overnight_automation_job(key TEXT PRIMARY KEY, payload TEXT)')
        fill(db)
        yield db


def test_inputs_use_every_original_observation_and_previous_exchange_session_only(source, tmp_path, monkeypatch):
    path = tmp_path / '20261009.zip'
    path.write_bytes(b'previous')
    dated(path, '2026-10-09T19:30')
    (tmp_path / '20261012.zip').write_bytes(b'current')

    def parse(raw, day):
        assert raw == b'previous' and day == date(2026, 10, 9)
        return stocks()

    monkeypatch.setattr(inputs.TdxDailyPackageService, 'parse_research_session', parse)
    ctx = inputs.capture(source, SIGNAL, [tmp_path], SLOTS)
    assert ctx['days'] == DAYS
    assert ctx['gaps'] == []
    assert ctx['daily']['packageId'] == sha256(b'previous').hexdigest()
    assert ctx['scans']['14:30'][-1]['median'] == 609.5
    path.unlink()
    source.execute('DELETE FROM overnight_automation_job')
    assert inputs.values(json.loads(json.dumps(ctx)), SIGNAL) == (.6, {'14:30': 1., '14:45': 0.})


@pytest.mark.parametrize('defect', ['missing', 'failed', 'replay', 'future', 'stale', 'tooFew', 'duplicate', 'snapshot',
                                     'late'])
def test_one_broken_scan_blocks_its_slot_without_backfilling_from_another_day(source, defect):
    key = f'{DAYS[2]}|SCAN|14:30'
    row = json.loads(source.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()[0])
    source.execute('DELETE FROM overnight_automation_job WHERE key=?', (key,))
    if defect == 'failed':
        row['status'] = 'FAILED'
    if defect == 'replay':
        row['sourceCode'] = 'REPLAY'
    if defect == 'future':
        row['observations'][0]['quoteAt'] = DAYS[2] + 'T14:20:01'
    if defect == 'stale':
        row['observations'][0]['quoteAt'] = DAYS[2] + 'T14:10:00'
    if defect == 'tooFew':
        row['observations'][0]['amount'] = 0
    if defect == 'duplicate':
        row['observations'].append(row['observations'][0])
    if defect == 'snapshot':
        row['snapshotAt'] = DAYS[2] + 'T14:21:00'
    if defect == 'late':
        row['snapshotAt'] = row['finishedAt'] = DAYS[2] + 'T14:30:00'
    if defect != 'missing':
        source.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (key, json.dumps(row)))
    ctx = inputs.capture(source, SIGNAL, [], SLOTS)
    assert ctx['gaps'] == [key, DAYS[-2] + '|DAILY']
    assert inputs.values(ctx, SIGNAL) == (None, {'14:30': None, '14:45': 0.})


def test_cannot_use_later_revisions_or_unparseable_packages(source, tmp_path):
    path = tmp_path / '20261009.zip'
    path.write_bytes(b'invalid')
    dated(path, SIGNAL + 'T14:30:01')
    assert inputs.capture(source, SIGNAL, [tmp_path], SLOTS)['daily'] is None
    dated(path, SIGNAL + 'T14:29:00')
    assert inputs.capture(source, SIGNAL, [tmp_path], SLOTS)['daily'] is None


def test_sealed_inputs_reject_calendar_drift_cutoff_and_inconsistent_coverage(source):
    ctx = inputs.capture(source, SIGNAL, [], SLOTS)
    for field in ('day', 'stamp', 'gaps', 'negative', 'package'):
        copy = deepcopy(ctx)
        if field == 'day':
            copy['days'][0] = DAYS[1]
        if field == 'stamp':
            copy['scans']['14:45'][-1]['snapshotAt'] = SIGNAL + 'T14:45:00'
        if field == 'gaps':
            copy['gaps'] = []
        if field == 'negative':
            copy['scans']['14:30'][0]['median'] = -10
        if field == 'package':
            first = local(datetime.fromisoformat(SIGNAL + 'T14:30')).timestamp()
            copy['daily'] = dict(day=DAYS[-2], breadth=.5, packageId='x', revision=int((first + 1) * 1e9))
        with pytest.raises(ValueError):
            inputs.values(copy, SIGNAL)
