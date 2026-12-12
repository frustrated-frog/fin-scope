from copy import deepcopy
from datetime import date, datetime
import json
import os
import sqlite3

import pytest

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.overnight import pool_audit, pool_outcomes, pool_trial
from test_overnight_pool_trial import DAY, SLOT, THROUGH, job
from test_tdx_package import package


def prices():
    first = {f'60000{i}.SH': (1000, 990) for i in range(5)}
    second = {f'60000{i}.SH': (p, 1000) for i, p in enumerate([1030, 970, 1030, 1050, 1150])}
    return {DAY: first, '2026-09-22': second}


@pytest.fixture
def archive():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key TEXT PRIMARY KEY, payload TEXT)')
    item = job()
    db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (item['key'], json.dumps(item)))
    yield db
    db.close()


def sample(archive, monkeypatch, daily):
    monkeypatch.setattr(pool_outcomes, 'packages', lambda *_: (daily, {}))
    report = pool_audit.evaluate(archive, [], THROUGH)
    assert json.dumps(report, allow_nan=False)
    return report['summary']['groups'][0]


def test_measures_every_observed_stock_and_separates_rule_exclusions_from_capacity(archive, monkeypatch):
    group = sample(archive, monkeypatch, prices())
    assert group['size'] == 2 and group['origin'] == 'REPLAY'
    assert group['selected']['strong'] == group['selected']['weak'] == 1
    assert group['outside']['strong'] == 3 and group['qualified']['strong'] == 2
    assert sum(r['strong'] for r in group['reasons']) == 3
    assert group['matched']['inside']['strongRate'] == 1
    assert group['matched']['outside']['mean'] == pytest.approx(.04)
    assert group['comparison']['base']['mean'] == 0
    assert group['comparison']['alternate']['mean'] == pytest.approx(.04)
    assert group['comparison']['withoutBest'] is None
    day = group['days'][0]
    assert day['examples'][0]['code'] == '600004.SH'
    assert day['qualifiedExamples'][0]['code'] == '600003.SH'
    assert day['qualifiedExamples'][0]['alternate']


def test_missing_replacement_price_invalidates_whole_pair_without_hiding_individual_outcomes(archive, monkeypatch):
    daily = prices()
    daily['2026-09-22']['600003.SH'] = (1050, 999)
    daily[DAY].pop('600004.SH')
    group = sample(archive, monkeypatch, daily)
    assert group['missing'] == {'REFERENCE_CHANGED': 1, 'NO_TRADE': 1}
    assert group['outside']['settled'] == group['outside']['strong'] == 1
    assert group['comparison'] == {'days': 0, 'changed': 0, 'windows': 1}


def test_pending_and_missing_packages_are_not_failures_or_negative_outcomes(archive):
    for through, reason in [(datetime(2026, 9, 22, 14, 59), 'PENDING'), (THROUGH, 'NO_PACKAGE')]:
        group = pool_audit.evaluate(archive, [], through)['summary']['groups'][0]
        assert group['missing'] == {reason: 5}
        assert group['selected']['mean'] is None and group['outside']['settled'] == 0
        assert group['matched']['days'] == group['comparison']['days'] == 0
        assert group['days'][0]['examples'] == []


def test_dated_packages_use_real_next_session_and_reject_future_revisions_and_corruption(tmp_path):
    windows = [{'day': '2026-10-09', 'target': '2026-10-12', 'rows': {'600519.SH': {}}}]
    files = []
    before = datetime(2026, 10, 12, 17)
    now = datetime(2026, 10, 12, 18)
    for day in ('20261009', '20261012'):
        path = tmp_path / (day + '.zip')
        path.write_bytes(package(date.fromisoformat(day)))
        stamp = local(now).timestamp()
        os.utime(path, (stamp, stamp))
        files.append(path)
    assert not pool_outcomes.packages(windows, [tmp_path], before)[0]
    daily, sources = pool_outcomes.packages(windows, [tmp_path], now)
    assert daily['2026-10-12'] == {'600519.SH': (1100, 1000)}
    assert len(sources['2026-10-09']['sha256']) == 64
    files[1].write_bytes(b'broken')
    os.utime(files[1], (stamp - 1, stamp - 1))
    daily, sources = pool_outcomes.packages(windows, [tmp_path], now)
    assert '2026-10-12' not in daily and sources['2026-10-12']['status'] == 'INVALID_PACKAGE'


def test_forward_replay_and_missed_windows_do_not_mix(archive, monkeypatch):
    frozen = job()
    frozen['key'] = DAY + '|SCAN|14:45'
    frozen['cutoff'] = '14:45'
    for field in ('startedAt', 'snapshotAt', 'finishedAt'):
        frozen[field] = DAY + 'T14:40:10'
    for row in frozen['observations']:
        row['quoteAt'] = DAY + 'T14:40:00'
    frozen['poolTrial'] = pool_trial.freeze(frozen, DAY, '14:45')
    archive.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (frozen['key'], json.dumps(frozen)))
    for key, status in [('2026-09-22|TAIL|14:30', 'MISSED'), ('2026-09-22|SCAN|14:45', 'FAILED'),
                        ('2026-09-22|TAIL|14:45', 'MISSED')]:
        archive.execute('INSERT INTO overnight_automation_job VALUES (?,?)',
                        (key, json.dumps({'status': status, 'finishedAt': '2026-09-22T14:50:00'})))
    monkeypatch.setattr(pool_outcomes, 'packages', lambda *_: (prices(), {}))
    summary = pool_audit.evaluate(archive, [], THROUGH)['summary']
    assert {(g['cutoff'], g['origin']) for g in summary['groups']} == {('14:30', 'REPLAY'), ('14:45', 'FORWARD')}
    assert summary['skipped'] == {'NO_SCAN': 1, 'INCOMPLETE': 1}


def test_density_of_outside_stocks_does_not_change_day_weights():
    inside = {'selected': True, 'qualified': True, 'return': -.03}
    outside = {'selected': False, 'qualified': True, 'return': .06}
    windows = [{'rows': [inside, outside]}, {'rows': [inside, {**outside, 'return': -.06}]}]
    dense = deepcopy(windows)
    dense[0]['rows'].extend([outside] * 15)
    assert pool_audit.matched(windows)['outside']['mean'] == pytest.approx(0)
    assert pool_audit.matched(dense)['outside']['mean'] == pytest.approx(0)
