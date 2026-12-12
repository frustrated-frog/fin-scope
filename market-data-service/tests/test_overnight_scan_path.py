from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import json
import sqlite3

import pytest

from finscope_market_data.overnight import scan_path, v2_ranking
from finscope_market_data.overnight.v2_evaluation import frozen, scan_comparison, scan_summary
from finscope_market_data.overnight.v2_evidence import DIRECTION
from test_overnight_v2 import panel


def install(db, day, slot, *, bad=False):
    key = day + '|SCAN|' + slot
    start = day + ('T14:40' if slot == '14:45' else 'T14:20')
    observations = [{'instrumentCode': str(i), 'amount': 1200 + i if slot == '14:45' else 1000,
                     'changePct': i / 5 if slot == '14:45' else 1, 'quoteAt': start + ':03'} for i in range(60)]
    if bad:
        observations[0]['quoteAt'] = start + ':42'
        observations[1]['amount'] = 900
        observations.append(observations[2])
        observations[3]['quoteAt'] = day + 'T14:25:02'
    job = {'phase': 'DISCOVER', 'key': key, 'status': 'COMPLETED', 'mode': 'TAIL_ENTRY',
           'signalDate': day, 'cutoff': slot, 'startedAt': start + ':00', 'snapshotAt': start + ':10',
           'finishedAt': start + ':11', 'observations': observations,
           'sourceCode': 'TENCENT_LIVE' if slot == '14:30' else 'EASTMONEY_LIVE'}
    db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (key, json.dumps(job)))


@pytest.fixture
def scans():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key PRIMARY KEY, payload)')
    windows = {}
    for (day, _), rows in panel().items():
        if day == '2026-09-09':
            day = '2026-09-10'
        for slot in ('14:30', '14:45'):
            install(db, day, slot)
        for i, row in enumerate(rows):
            row['market'] = {'relative': i / 100, 'drawdown': -.015, 'breadth': .65,
                             'receivedAt': day + 'T14:35:48'}
            row['scanQuote'] = {'at': day + 'T14:35:26', 'return': i / 400}
            row['forecasts']['10:00'] = {'JOINT': .0001 * i}
            row['labels']['10:00'] = row['labels']['OPEN']
            row['cutoff'] = '14:45'
        windows[day, '14:45'] = rows
    scan_path.enrich(db, windows)
    yield db, windows
    db.close()


DECISION = datetime(2026, 9, 10, 14, 45)
KEY = ('2026-09-10', '14:45')


def compute(windows):
    return v2_ranking.study(windows, DECISION, windows[KEY], 20)['scanPath']


def test_returns_use_ratios_and_only_valid_unique_contemporaneous_observations(scans):
    db, windows = scans
    day, _ = KEY
    rows = windows[KEY]
    db.execute('DELETE FROM overnight_automation_job WHERE key=?', (day + '|SCAN|14:45',))
    install(db, day, '14:45', bad=True)
    rows[4]['market']['receivedAt'] = day + 'T14:40:04'
    scan_path.enrich(db, windows)
    assert all(r['pathReason'] == 'UNPAIRED_QUOTE' and 'path' not in r for r in rows[:4])
    assert rows[4]['pathReason'] == 'NO_MIDPOINT'
    path = rows[7]['path']
    assert path['peers'] == 56 and path['move'] == pytest.approx(101.4 / 101 - 1)
    assert path['turnoverShare'] == pytest.approx(207 / 1207)
    assert path['lastMove'] == pytest.approx(1.014 / 1.0175 - 1)
    assert path['vsEarlierHigh'] == pytest.approx(.985 * 1.014 / 1.0175 - 1)
    assert path['sources'] == ['TENCENT_LIVE', 'EASTMONEY_LIVE']
    result = compute(windows)
    assert all(row['fallback'] for row in result['scanPath']['ranking'])


def test_missing_or_late_prior_scan_keeps_entire_day_and_original_rank(scans):
    db, windows = scans
    db.execute("""UPDATE overnight_automation_job SET payload=json_set(payload,'$.finishedAt',?)
                  WHERE key=?""", (KEY[0] + 'T14:30:00', KEY[0] + '|SCAN|14:30'))
    scan_path.enrich(db, windows)
    path = compute(windows)
    for method in ('scanPath', 'scanControl'):
        assert [r['code'] for r in path[method]['ranking']] == list('9876543210')
        assert all(r['reason'] == 'NO_SCAN' and r['calibrated'] == r['original']
                   for r in path[method]['direction']['rows'])
    assert scan_path.compatible(path, DECISION, windows[KEY], 20)


def test_training_uses_only_published_days_and_control_does_not_consume_path(scans):
    _, windows = scans
    old = compute(windows)
    assert old['directionFit']['days'] == 8 and old['rankFit']['samples'] == 80
    assert old['directionFit']['through'] < DECISION.isoformat()
    for r in windows[KEY]:
        r['labels'].clear()
    assert old == compute(windows)
    windows[KEY][2]['path']['relative'] = .4
    new = compute(windows)
    assert new['scanControl'] == old['scanControl'] and new['scanPath'] != old['scanPath']
    assert sum(r['calibrated'] - r['original'] for r in new['scanPath']['ranking']) == pytest.approx(0)
    for r in windows['2026-09-08', '14:45']:
        r['labels'][DIRECTION] = (DECISION.isoformat(), 0)
    assert 'scanPath' not in v2_ranking.study(windows, DECISION, windows[KEY], 20)


def test_complete_pairing_freezes_positions_and_does_not_replace_missing_outcomes(scans):
    _, windows = scans
    path, rows = compute(windows), windows[KEY]
    del rows[-1]['labels']['10:00']
    plans = defaultdict(dict)
    entry = {'study': {'scanPath': path}, 'day': KEY[0], 'cutoff': KEY[1], 'pairs': []}
    scan_comparison(entry, path, rows, plans)
    assert all('9' in item['missing'] for item in entry['pairs'])
    summary = scan_summary([entry])
    assert summary['groups'][1] == {'k': 3, 'windows': 1, 'paired': 0}
    assert summary['verified'] == summary['mixedSources'] == 10
    assert plans['14:45', 'scanBase'][KEY[0]] == list('987')
    assert {method for _, method in plans} == {'scanBase', 'scanControl', 'scanPath'}


def test_wrong_versions_late_predictions_and_mismatched_rosters_are_not_forward_evidence(scans):
    db, windows = scans
    path = compute(windows)
    assert scan_path.compatible(path, DECISION, windows[KEY], 20)
    assert not scan_path.compatible(path, DECISION, windows[KEY], 10)
    assert not scan_path.compatible({**path, 'version': 'old'}, DECISION, windows[KEY], 20)
    assert not scan_path.compatible(path, DECISION, windows[KEY][:-1], 20)
    broken = deepcopy(path)
    broken['scanControl']['direction']['rows'][1]['reportId'] = 'changed'
    assert not scan_path.compatible(broken, DECISION, windows[KEY], 20)
    broken = deepcopy(path)
    broken['rankFit']['through'] = DECISION.isoformat()
    assert not scan_path.compatible(broken, DECISION, windows[KEY], 20)
    value = {'version': v2_ranking.VERSION, 'asOf': DECISION.isoformat(), 'origin': 'FORWARD',
             'computedAt': KEY[0] + 'T14:50:00', 'scanPath': path}
    job = {'phase': 'PREDICT', 'mode': 'TAIL_ENTRY', 'signalDate': KEY[0], 'cutoff': '14:45',
           'finishedAt': value['computedAt'], 'shadowStudy': value}
    db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (KEY[0] + '|TAIL|14:45', json.dumps(job)))
    assert 'scanPath' not in frozen(db, datetime(2026, 9, 11))[KEY]


def test_failure_is_local_to_the_scan_experiment(scans, monkeypatch):
    _, windows = scans

    def fail(*args):
        raise ValueError('invalid scan')

    monkeypatch.setattr(scan_path, 'predict', fail)
    result = v2_ranking.study(windows, DECISION, windows[KEY], 20)
    assert result['scanPathError'] == 'ValueError'
    assert result['targets']['10:00']['rows'] and result['staged']['direction']


def test_same_feed_recheck_is_auditable_but_never_used_in_either_prediction(scans):
    db, windows = scans
    before = compute(windows)
    day, _ = KEY
    row = windows[KEY][1]
    assert 'sameSource' not in row
    row['scanQuote'].update(price=10., amount=1e8, source='TENCENT_BATCH_A_SPOT', receivedAt=day + 'T14:35:40')
    for suffix, minute in [('CHECK', '43'), ('FINAL', '44')]:
        key = day + '|PREWARM|14:45|' + suffix
        at = day + 'T14:' + minute
        quote = {'instrumentCode': row['code'], 'source': 'TENCENT_BATCH_A_SPOT', 'price': 10.2,
                 'amount': 1.25e8, 'quoteAt': at + ':05', 'receivedAt': at + ':10'}
        job = {'phase': 'PREWARM', 'key': key, 'mode': 'TAIL_ENTRY', 'status': 'COMPLETED',
               'startedAt': at + ':02', 'finishedAt': at + ':11', 'signalDate': day, 'cutoff': '14:45',
               'verified': {row['code']: quote}}
        db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (key, json.dumps(job)))
    scan_path.enrich(db, windows)
    check = row['sameSource']
    assert check['move'] == pytest.approx(.02) and check['turnoverShare'] == pytest.approx(.2)
    assert check['end'] == day + 'T14:44:05'
    after = compute(windows)
    assert after['scanControl'] == before['scanControl']
    for r in after['scanPath']['direction']['rows']:
        r.pop('sameSource', None)
    assert after == before
    db.execute("""UPDATE overnight_automation_job SET payload=json_set(payload,'$.finishedAt',?)
                  WHERE key LIKE '%|FINAL'""", (day + 'T14:45:00',))
    scan_path.enrich(db, windows)
    assert row['sameSource']['end'] == day + 'T14:43:05'
    row['scanQuote']['source'] = 'OTHER'
    scan_path.enrich(db, windows)
    assert 'sameSource' not in row
    row['scanQuote'].update(source='TENCENT_BATCH_A_SPOT', amount=2e8)
    scan_path.enrich(db, windows)
    assert 'sameSource' not in row
