from datetime import datetime
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import previous_pool as prior, regime_evidence
from finscope_market_data.overnight.automation_store import AutomationStore
from finscope_market_data.overnight.joint_dataset import PROTOCOL, JointProfile
from finscope_market_data.overnight.joint_research import OvernightJointResearch
from finscope_market_data.overnight.joint_validation import summarize_forward
from finscope_market_data.overnight.store import OvernightStore
from test_overnight import history, request


@pytest.fixture()
def scene(tmp_path, monkeypatch):
    bars = history(12)
    day = bars[-1].ended_at.date()
    previous = previous_session(day)
    decision = datetime.fromisoformat(f'{day}T14:30:00')
    codes = [f'6000{i:02d}.SH' for i in range(21)]
    universe = hashlib.sha256('|'.join(codes).encode()).hexdigest()
    pool = {'fingerprint': universe, 'members': [{'instrumentCode': code, 'joinedAt': '2026-01-02T09:00:00'}
                                               for code in codes]}
    meta = {prior.POOL_KEY: pool}
    path = tmp_path / f'{previous:%Y%m%d}.zip'
    stamp = local(datetime.fromisoformat(f'{previous}T20:00:00')).timestamp()
    path.write_bytes(b'example')
    os.utime(path, (stamp, stamp))

    def parse(content, trading_day, **kwargs):
        assert trading_day == previous and content == b'example'
        assert kwargs == {'a_shares_only': True}
        return [SimpleNamespace(symbol=SimpleNamespace(code=code[:6], market=SimpleNamespace(value='SH')),
                                open=10, close=11 if i < 12 else 9, amount=1, volume=0 if i == 20 else 1)
                for i, code in enumerate(codes + ['605999.SH'])]

    monkeypatch.setattr(prior.TdxDailyPackageService, 'parse', parse)
    return meta, universe, decision, path, bars


def test_package_requires_matching_membership_prior_session_and_available_revision(scene):
    meta, universe, decision, path, _ = scene
    snapshot = prior.fallback(meta, [path.parent], decision, universe)
    assert prior.valid(snapshot, decision, universe)
    assert snapshot['upShare'] == .6 and snapshot['count'] == 20 and snapshot['mean'] == pytest.approx(.02)
    assert not prior.valid({**snapshot, 'mean': .5}, decision, universe)
    assert not prior.valid(snapshot, decision, 'other')
    assert not prior.fallback(meta, [path.parent], decision, 'other')
    original = meta[prior.POOL_KEY]['members'][0]
    original['joinedAt'] = decision.isoformat()
    assert not prior.fallback(meta, [path.parent], decision, universe)
    original['joinedAt'] = '2026-01-02T09:00:00'
    for t in (decision, datetime.fromisoformat(snapshot['date'] + 'T14:50:00')):
        stamp = local(t).timestamp()
        os.utime(path, (stamp, stamp))
        assert not prior.fallback(meta, [path.parent], decision, universe)
    path.unlink()
    assert not prior.fallback(meta, [path.parent], decision, universe)


def test_supplement_is_frozen_before_decision_and_never_promotes_an_unverified_source(scene, monkeypatch):
    data, universe, decision, path, bars = scene
    day = decision.date()
    previous = previous_session(day)
    store = OvernightStore(path.parent / 'live.db')
    meta = AutomationStore(store)
    meta.put(prior.POOL_KEY, data[prior.POOL_KEY])
    research = OvernightJointResearch(store, meta, [path.parent])
    profile = JointProfile('TAIL_ENTRY', '14:30', 20)
    gate = {'key': f'{profile.key}|10:00', 'eligible': True, 'dayCount': 60, 'status': 'QUALIFIED'}
    meta.put('jointForward', {'computedAt': f'{day}T12:00:00', 'groups': [gate]})
    artifact = {'id': 'a', 'protocol': PROTOCOL, 'profile': profile.dump(), 'universeFingerprint': universe,
                'createdAt': f'{day}T12:00:00', 'labelsThrough': f'{previous}T15:00:00',
                'context': {}, 'data': {'fingerprint': 'test', 'symbolCount': 20}, 'targets': {'10:00': {'model': {}}}}
    monkeypatch.setattr(research.models, 'latest', lambda *_: artifact)
    monkeypatch.setattr('finscope_market_data.overnight.joint_research.prediction',
                        lambda *_: {'calibrationStatus': 'FITTED', 'qualified': True})
    report = {'dataThrough': decision.isoformat(), 'referencePrice': 20, 'jointResearch': {'cohort': 'AUTOMATIC'},
              'targets': [{'target': '10:00', 'status': 'WATCH', 'upProbability': .4, 'expectedNetReturn': -.001}]}
    research.attach(report, request(day), bars)
    assert report['jointResearch']['contextDate'] == str(previous)
    assert report['targets'][0]['joint']['status'] == 'AVAILABLE' and not report['targets'][0]['joint']['adopted']
    assert report['targets'][0]['joint']['contextSource'] == prior.SOURCE
    assert not artifact['context']
    path.unlink()
    with store.connect() as db:
        db.execute('INSERT INTO overnight_joint_artifact VALUES (?,?,?,?,?,?)',
                   ('a', profile.key, artifact['createdAt'], artifact['labelsThrough'], json.dumps(artifact), b''))
        db.execute('INSERT INTO overnight_prediction VALUES (?,?,?,?,?)',
                   ('r', 'k', decision.isoformat(), json.dumps(report), '[]'))
        tape = regime_evidence.context(db, decision, 'r', profile.key, universe)
        assert tape['source'] == prior.SOURCE and tape['breadth'] == .6
        report['jointResearch']['contextSnapshot']['count'] -= 1
        db.execute('UPDATE overnight_prediction SET payload=?', (json.dumps(report),))
        assert not regime_evidence.context(db, decision, 'r', profile.key, universe)
    record = {**report, 'signalDate': str(day), 'id': 'r', 'evidenceKind': 'FORWARD', 'mode': 'TAIL_ENTRY',
              'cutoff': '14:30', 'targetDate': '2026-01-30', 'costBps': 20, 'generatedAt': decision.isoformat(),
              'instrumentCode': '605058.SH', 'outcome': {'targets': [{'target': '10:00', 'actualNetReturn': .02}]}}
    stats = summarize_forward(SimpleNamespace(iter_history=lambda: [record]), datetime(2026, 2, 1))
    assert len(stats['groups']) == 4 and all(g['pairedCount'] == 0 for g in stats['groups'])
