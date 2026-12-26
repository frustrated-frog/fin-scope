from copy import deepcopy
from datetime import datetime, timedelta
import json

import pytest

from finscope_market_data.overnight import automation, morning_rank_forward as rank, v2_evaluation
from finscope_market_data.overnight.return_distribution import digest
from test_overnight_automation import flow
from test_overnight_morning_pool import sample
from test_overnight_morning_rank_training import WEEK, cli, release, version

SIGNAL = str(WEEK)
LATE = datetime.fromisoformat(SIGNAL + 'T14:45:00')


def entry(cut):
    values = [.90, .73, .14, .15, .16, .10]
    if cut == '14:45':
        values.pop()
    item = sample(cut, day=SIGNAL, values=values)
    instant = datetime.fromisoformat(f'{SIGNAL}T{cut}')
    item['study'].update(version=v2_evaluation.VERSION, costBps=20, asOf=instant.isoformat(),
                         computedAt=(instant + timedelta(seconds=10)).isoformat())
    return item


def save(auto, item, delay=20):
    cut = item['cutoff']
    t = datetime.fromisoformat(f'{SIGNAL}T{cut}')
    job = auto.store.claim(f'{SIGNAL}|TAIL|{cut}', t,
                           dict(phase='PREDICT', signalDate=SIGNAL, cutoff=cut, mode='TAIL_ENTRY'))
    auto.store.finish(job, t + timedelta(seconds=delay), status='COMPLETED', shadowStudy=item['study'])


def setup(auto, monkeypatch):
    early, late = entry('14:30'), entry('14:45')
    save(auto, early)
    cli.save(release.location(auto.service.store.path, WEEK), version())
    seen = []

    def vector(db, decision, row, cost):
        seen.append((row['code'], decision.isoformat(), cost))
        return [float(row['code']), *([0.] * 25)]

    monkeypatch.setattr(rank.continuation_evidence, 'morning_matches', lambda study, key, cost: True)
    monkeypatch.setattr(rank.continuation_evidence, 'vector', vector)
    return early, late, seen


def test_capture_after_second_window_freezes_its_own_inputs_and_keeps_earlier_only_names(flow, monkeypatch):
    auto, *_ = flow
    early, late, seen = setup(auto, monkeypatch)
    studies = {e['cutoff']: e['study'] for e in (early, late)}
    timestamps = iter([LATE + timedelta(seconds=10), LATE + timedelta(seconds=12)])
    monkeypatch.setattr(auto, 'clock', timestamps.__next__)
    monkeypatch.setattr(automation, 'forward_study', lambda *args: deepcopy(late['study']))
    summary = {}
    auto._attach_study(summary, LATE, [], [], 20)
    late['study'] = summary['shadowStudy']
    value = late['study']['morningRank']
    assert late['study']['computedAt'] < value['sealedAt']
    assert value['origin'] == 'FORWARD' and not value['eligible']
    assert value['selected'] == ['4', '5'] and value['status'] == 'RANKED'
    assert seen == [(str(i), f'{SIGNAL}T14:45:00', 20) for i in range(5)] + [('5', f'{SIGNAL}T14:30:00', 20)]
    seen.clear()
    rows = rank.verified(value, SIGNAL, studies, 20)
    assert len(rows) == 6 and not seen
    assert {r['code'] for r in rows if r['trial'] > .5} == {'0', '1'}
    assert late['study']['morningPool'] == studies['14:45']['morningPool']
    save(auto, late)
    with auto.service.store.connect() as db:
        saved = v2_evaluation.frozen(db, LATE + timedelta(minutes=1))[SIGNAL, '14:45']
        assert saved['morningRank'] == value
        db.execute("UPDATE overnight_automation_job SET payload=json_set(payload,'$.finishedAt',?) WHERE key=?",
                   ((LATE + timedelta(seconds=11)).isoformat(), f'{SIGNAL}|TAIL|14:45'))
        invalid = v2_evaluation.frozen(db, LATE + timedelta(minutes=1))[SIGNAL, '14:45']
        assert 'morningRank' not in invalid and invalid['morningRankError'] == 'INVALID_WINDOW'
        assert invalid['morningPool'] == saved['morningPool']


def test_reject_stale_cost_tampered_selection_missing_vectors_and_late_record(flow, monkeypatch):
    auto, _, *_ = flow
    early, late, seen = setup(auto, monkeypatch)
    studies = {e['cutoff']: e['study'] for e in (early, late)}

    def capture(seconds=30):
        return rank.capture(auto.service.store, LATE, late['study'], lambda: LATE + timedelta(seconds=seconds))

    assert capture(300) is None and capture(9) is None
    value = capture()
    assert value and seen
    for change in ('order', 'vector', 'model', 'parent'):
        altered = deepcopy(value)
        if change == 'order':
            altered['selected'] = ['0', '1']
        elif change == 'vector':
            altered['vectors'].pop('2')
        elif change == 'model':
            altered['release']['model']['through'] = SIGNAL
        else:
            altered['parents']['14:30'] = 'stale'
        altered.pop('fingerprint')
        altered['fingerprint'] = digest(altered)
        with pytest.raises(ValueError):
            rank.verified(altered, SIGNAL, studies, 20)
    late['study']['costBps'] = 30
    with pytest.raises(ValueError, match='cohort'):
        capture()
    late['study']['costBps'] = 20
    monkeypatch.setattr(rank.continuation_evidence, 'vector', lambda *args: None)
    with pytest.raises(ValueError, match='features'):
        capture()


def test_no_release_or_prior_job_and_corrupt_release_do_not_affect_the_primary(flow, monkeypatch):
    auto, now, *_ = flow
    now[0] = LATE + timedelta(seconds=12)
    current = entry('14:45')['study']
    monkeypatch.setattr(automation, 'forward_study', lambda *args: deepcopy(current))

    def attach():
        result = {}
        auto._attach_study(result, LATE, [], [], 20)
        assert 'shadowError' not in result
        value = result['shadowStudy']
        assert value['morningMove'] == current['morningMove'] and 'morningRank' not in value
        return value

    assert 'morningRankError' not in attach()
    path = release.location(auto.service.store.path, WEEK)
    cli.save(path, version())
    assert 'morningRankError' not in attach()
    path.write_text(json.dumps({'version': 'bad'}))
    assert attach()['morningRankError'] == 'ValueError'
