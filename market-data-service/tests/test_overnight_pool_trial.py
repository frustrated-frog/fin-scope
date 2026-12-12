from copy import deepcopy
from datetime import datetime
import json

import pytest

from finscope_market_data.overnight import pool_trial
from test_overnight_automation import flow

DAY = '2026-09-21'
SLOT = '14:30'
THROUGH = datetime(2026, 9, 23)


def scan():
    observations = []
    candidates = []
    for i in range(5):
        code = f'60000{i}.SH'
        reasons = ['WEAK_OR_ONE_PRICE'] if i in (1, 4) else []
        observations.append({'instrumentCode': code, 'instrumentName': str(i), 'selected': i < 2,
                             'quoteAt': DAY + 'T14:20:00', 'amount': (i + 1) * 100_000_000, 'changePct': i,
                             'ruleRejectionReasons': reasons, 'broadEligible': i != 4,
                             'rejectionReasons': [] if i < 2 else reasons or ['ACQUISITION_LIMIT']})
        if i < 2:
            candidates.append({'instrumentCode': code, 'selectionLane': 'BROAD_RESEARCH' if i else 'MOMENTUM'})
    return {'candidates': candidates, 'observations': observations, 'sourceCode': 'EASTMONEY_LIVE'}


def job():
    stamp = DAY + 'T14:20:01'
    return {**scan(), 'key': DAY + '|SCAN|' + SLOT, 'signalDate': DAY, 'cutoff': SLOT,
            'status': 'COMPLETED', 'mode': 'TAIL_ENTRY', 'phase': 'DISCOVER',
            'startedAt': stamp, 'snapshotAt': stamp, 'finishedAt': stamp}


def test_same_size_liquidity_arm_preserves_strength_slots_and_never_overrides_exclusions():
    data = scan()
    original = deepcopy(data)
    plan = pool_trial.freeze(data, DAY, SLOT)
    assert plan['base'] == ['600000.SH', '600001.SH']
    assert plan['alternate'] == ['600000.SH', '600003.SH']
    assert data == original
    data['observations'].reverse()
    assert pool_trial.freeze(data, DAY, SLOT) == plan
    for row in data['observations']:
        if not row['selected']:
            row['broadEligible'] = False
    assert pool_trial.freeze(data, DAY, SLOT)['alternate'] == plan['base']


def test_missing_ratio_only_counts_for_verified_fallback_and_replay_keeps_unknowns_out():
    data = scan()
    last = data['observations'][3]
    last.pop('broadEligible')
    last['ruleRejectionReasons'] = ['MISSING_VOLUME_RATIO']
    assert pool_trial.freeze(data, DAY, SLOT)['alternate'][-1] == '600002.SH'
    data['sourceCode'] = 'TENCENT_LIVE'
    assert pool_trial.freeze(data, DAY, SLOT)['alternate'][-1] == '600003.SH'
    last['ruleRejectionReasons'].append('LOW_LIQUIDITY')
    assert pool_trial.freeze(data, DAY, SLOT)['alternate'][-1] == '600002.SH'


def test_only_unchanged_timely_trials_count_as_forward():
    entry = job()
    assert pool_trial.read_window(entry, DAY, SLOT, THROUGH)['origin'] == 'REPLAY'
    entry['poolTrial'] = pool_trial.freeze(entry, DAY, SLOT)
    assert pool_trial.read_window(entry, DAY, SLOT, THROUGH)['origin'] == 'FORWARD'
    assert not pool_trial.read_window(entry, DAY, SLOT, datetime(2026, 9, 21, 14, 20))
    for changes in [{'finishedAt': DAY + 'T14:30:00'}, {'poolTrial': None}, {'poolTrialError': 'ValueError'},
                    {'phase': 'PREDICT'}, {'key': DAY + '|RECOVERY|' + SLOT}]:
        assert not pool_trial.read_window({**entry, **changes}, DAY, SLOT, THROUGH)
    entry['observations'][2]['amount'] += 1
    assert not pool_trial.read_window(entry, DAY, SLOT, THROUGH)
    entry.pop('poolTrial')
    entry['observations'][2]['quoteAt'] = DAY + 'T14:24:00'
    assert not pool_trial.read_window(entry, DAY, SLOT, THROUGH)


def test_freeze_rejects_duplicates_and_mismatched_selection():
    data = scan()
    data['observations'].append(data['observations'][0])
    with pytest.raises(ValueError):
        pool_trial.freeze(data, DAY, SLOT)
    data = scan()
    data['observations'][0]['selected'] = False
    with pytest.raises(ValueError):
        pool_trial.freeze(data, DAY, SLOT)


@pytest.mark.parametrize('broken', [False, True])
def test_scan_persists_once_and_shadow_errors_do_not_break_primary_pool(flow, broken):
    auto, now, calls, _ = flow
    data = scan()
    if broken:
        data['observations'][0].pop('amount')
    auto.scanner.scan = lambda *_: deepcopy(data)
    auto.tick()
    auto.tick()
    saved = auto.store.job(DAY + '|SCAN|' + SLOT)
    assert saved['status'] == 'COMPLETED' and saved['candidates'] == data['candidates']
    assert not calls
    if broken:
        assert saved['poolTrialError'] == 'KeyError' and 'poolTrial' not in saved
    else:
        assert pool_trial.read_window(saved, DAY, SLOT, THROUGH)['origin'] == 'FORWARD'
        assert json.dumps(saved['poolTrial'], allow_nan=False)
