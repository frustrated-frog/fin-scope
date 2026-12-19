from datetime import date, datetime
import gzip
import hashlib
import json
import sqlite3

import numpy as np
import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import continuation as model, continuation_evidence as evidence
from finscope_market_data.overnight.direction_dataset import FEATURES, direction_features
from finscope_market_data.overnight.engine import group_bars
from finscope_market_data.overnight.v2_evaluation import direction_errors, direction_summary, frozen, pair
from finscope_market_data.overnight.v2_evidence import DIRECTION
from finscope_market_data.overnight.v2_ranking import VERSION
from test_overnight import history


def sample_panel():
    rng = np.random.default_rng(172)
    day = date(2026, 1, 5)
    direction, trades = [], []
    for _ in range(165):
        following = next_session(day)
        for code in range(20):
            x = rng.normal(0, .01, len(FEATURES)).tolist()
            basic = {'signalDate': str(day), 'features': x, 'instrumentCode': str(code)}
            direction.append({**basic, 'exitAt': f'{following}T15:00:00', 'actualReturn': x[14]})
            trades.append({**basic, 'exitAt': f'{following}T10:00:00', 'actualNetReturn': -x[19], 'target': '10:00'})
        day = following
    return {'directionRows': direction, 'tradeRows': trades}


def test_split_purges_unmatured_labels_and_keeps_all_evaluation_outcomes():
    panel = sample_panel()
    panel['directionRows'][0]['trainingEligible'] = False
    panel['directionRows'][-1]['actionAffected'] = True
    panel['tradeRows'][40]['features'] = [0] * len(FEATURES)
    panel['tradeRows'][80]['exitAt'] = '2026-12-25T10:00:00'
    data = model.samples(panel, '2026-12-01', False)
    assert np.isnan(data[4][40]) and np.isnan(data[4][80])
    assert not data[5][0]
    result = model.train(panel, '2026-12-01', False)
    audit = result['audit']
    assert audit['trainingThrough'] < audit['calibrationStart']
    assert audit['trainingDays'] >= 80 and audit['rankSamples'] < audit['samples']
    test = audit['holdout']
    assert test['calibrationThrough'] < test['start'] and test['samples'] == 600
    assert test['topExcess'] > 0 and test['recall'] > .85
    assert test['precision'] > .85 and test['falsePositive'] < .15
    assert model.train(panel, '2026-02-01', False) is None
    before = model.fit(data, test['start'])
    data[2][data[1] >= test['start']] = 1000
    data[3][data[1] >= test['start']] = False
    after = model.fit(data, test['start'])
    assert before['audit'] == after['audit']
    np.testing.assert_array_equal(before['classifier'].coef_, after['classifier'].coef_)


def test_watch_caps_false_positives_in_each_half_and_does_not_relabel_probability():
    days = np.repeat(['A', 'B'], 10)
    p = np.tile([.42] * 3 + [.38] * 7, 2)
    up = p > .4
    assert model.threshold(p, up, days) == .42
    assert model.threshold(p, ~up, days) == 1.
    up[10:] = ~up[10:]
    assert model.threshold(p, up, days) == 1.
    row = {'reportId': '1', 'code': 'A', 'labels': {DIRECTION: ('2026-01-08', 1)}, 'up': .35}
    errors = direction_errors([row], [{**row, 'calibrated': .42, 'watch': True}])
    summary = direction_summary('14:30', [errors], [])
    assert summary['shadowRecall'] == 1 and summary['fixedRecall'] == 0
    assert summary['shadow'] == pytest.approx(.58 ** 2)
    assert summary['added'] == summary['addedUp'] == 1
    assert summary['shadowFalsePositive'] is None and summary['originalPrecision'] is None
    assert model.weights(np.array(['a', 'a', 'b'])).tolist() == [.5, .5, 1]


def test_weekly_source_ignores_newer_different_cost_unavailable_and_purged(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_joint_artifact(id,profile_key,created_at,labels_through,payload,panel)')
    profile = 'TAIL_ENTRY|14:45|20'
    features = json.dumps({'closeDirection': {'features': list(FEATURES)}})
    for ident, key, stamp in [('old', profile, '2026-12-06'), ('current', profile, '2026-12-07'),
                              ('other', 'TAIL_ENTRY|14:45|10', '2026-12-06')]:
        db.execute('INSERT INTO overnight_joint_artifact VALUES (?,?,?,?,?,?)',
                   (ident, key, stamp, '2026-12-04T15:00:00', features, gzip.compress(bytes(range(256)) * 1000)))
    decision = datetime(2026, 12, 10, 14, 45)
    monkeypatch.setattr(evidence, 'cached_model', lambda db, identifier, *_: identifier)
    assert evidence.weekly_model(db, decision, profile)[0] == 'old'
    db.execute("UPDATE overnight_joint_artifact SET panel='purged' WHERE id='old'")
    assert evidence.weekly_model(db, decision, profile) is None
    assert evidence.weekly_model(db, datetime(2026, 12, 23), profile) is None
    db.close()


def test_legacy_reconstruction_requires_exact_hash_and_frozen_vectors_survive_revisions():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_prediction(id,payload)')
    db.execute('CREATE TABLE overnight_effective_minute(code,ended_at,payload)')
    db.execute('CREATE TABLE overnight_historical_minute(code,ended_at,payload)')
    bars = history(10)
    day = bars[-1].ended_at.date()
    decision = datetime.fromisoformat(f'{day}T14:45')
    grouped = group_bars(bars)
    code = '605058.SH'
    x = direction_features(grouped, day, '14:45', code)
    fresh = {'group': 'FRESH', 'featureFingerprint': hashlib.sha256(json.dumps(x).encode()).hexdigest()}
    item = {'code': code, 'reportId': 'r'}
    report = {'id': 'r', 'instrumentCode': code, 'signalDate': str(day), 'cutoff': '14:45', 'costBps': 20,
              'mode': 'TAIL_ENTRY', 'evidenceKind': 'FORWARD', 'dataThrough': decision.isoformat(),
              'generatedAt': f'{day}T14:46:00', 'jointResearch': {'cohort': 'AUTOMATIC'},
              'closeDirection': {'freshModels': [fresh], 'referencePrice': grouped[day]['14:45'].close}}
    db.execute('INSERT INTO overnight_prediction VALUES (?,?)', ('r', json.dumps(report)))
    db.executemany('INSERT INTO overnight_effective_minute VALUES (?,?,?)',
                   [(code, b.ended_at.isoformat(), b.model_dump_json()) for b in bars])
    assert evidence.vector(db, decision, item, 20) == x
    assert evidence.vector(db, decision, item, 10) is None
    db.execute('DELETE FROM overnight_effective_minute WHERE ended_at=?', (f'{day}T14:25:00',))
    assert evidence.vector(db, decision, item, 20) is None
    report['jointResearch']['continuationFeatures'] = x
    db.execute('UPDATE overnight_prediction SET payload=?', (json.dumps(report),))
    assert evidence.vector(db, decision, item, 20) == x
    x[0] = 10
    db.execute('UPDATE overnight_prediction SET payload=?', (json.dumps(report),))
    assert evidence.vector(db, decision, item, 20) is None
    db.close()


def test_original_minutes_restore_legacy_features_without_using_revised_quotes():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_prediction(id,payload,inputs)')
    bars = history(10)
    day = bars[-1].ended_at.date()
    decision = datetime.fromisoformat(f'{day}T14:45')
    bars = [b for b in bars if b.ended_at <= decision]
    code = '605058.SH'
    x = direction_features(group_bars(bars), day, '14:45', code)
    fresh = {'group': 'FRESH', 'featureFingerprint': hashlib.sha256(json.dumps(x).encode()).hexdigest()}
    item = {'code': code, 'reportId': 'r'}
    inputs = [b.model_dump(mode='json', exclude={'volume'}) for b in bars]
    report = {'id': 'r', 'instrumentCode': code, 'signalDate': str(day), 'cutoff': '14:45', 'costBps': 20,
              'mode': 'TAIL_ENTRY', 'evidenceKind': 'FORWARD', 'dataThrough': decision.isoformat(),
              'generatedAt': f'{day}T14:46:00', 'jointResearch': {'cohort': 'AUTOMATIC'},
              'inputFingerprint': evidence.input_fingerprint(inputs),
              'closeDirection': {'freshModels': [fresh], 'referencePrice': bars[-1].close}}
    db.execute('INSERT INTO overnight_prediction VALUES (?,?,?)', ('r', json.dumps(report), json.dumps(inputs)))
    assert evidence.vector(db, decision, item, 20) == x
    # A revision outside the feature window still invalidates the original snapshot.
    changed = [{**inputs[0], 'amount': 1.}, *inputs[1:]]
    db.execute('UPDATE overnight_prediction SET inputs=?', (json.dumps(changed),))
    assert evidence.vector(db, decision, item, 20) is None
    for invalid in [inputs[:-1], inputs + [inputs[-1]], inputs + [{**inputs[-1], 'ended_at': f'{day}T14:50:00'}]]:
        report['inputFingerprint'] = evidence.input_fingerprint(invalid)
        db.execute('UPDATE overnight_prediction SET payload=?, inputs=?', (json.dumps(report), json.dumps(invalid)))
        assert evidence.vector(db, decision, item, 20) is None
    report['inputFingerprint'] = evidence.input_fingerprint(inputs)
    fresh['featureFingerprint'] = 'different'
    db.execute('UPDATE overnight_prediction SET payload=?, inputs=?', (json.dumps(report), json.dumps(inputs)))
    assert evidence.vector(db, decision, item, 20) is None
    db.execute("UPDATE overnight_prediction SET inputs='{'")
    assert evidence.vector(db, decision, item, 20) is None
    db.close()


def test_fallback_keeps_original_slot_and_missing_top_outcome_is_never_replaced():
    rows = [{'code': c, 'reportId': c, 'forecasts': {'10:00': {'JOINT': -i}},
             'labels': {'10:00': ('2026-12-08', .02)}} for i, c in enumerate('ABCD')]
    estimates = [{'code': c, 'reportId': c, **({'score': i} if i != 1 else {})} for i, c in enumerate('ABCD')]
    ranked = evidence.reorder(estimates, rows)
    assert [r['code'] for r in ranked] == list('DBCA')
    rows[-1]['labels'] = {}
    assert pair(rows, ranked, '10:00', 3)['missing'] == ['D']


def test_frozen_holdings_combine_only_timely_compatible_studies():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key,payload)')
    day = '2026-12-10'
    for code, version, time in [('a', model.VERSION, '15:16'), ('b', model.VERSION, '15:20'),
                                ('c', 'old', '15:20'), ('d', model.VERSION, '18:00')]:
        extra = {'version': version, 'createdAt': '2026-12-06', 'labelsThrough': '2026-12-04',
                 'artifactId': 'id', 'profile': 'AFTER_CLOSE_HOLDING|15:00|10', 'direction': {'rows': [{'code': code}]}}
        study = {'version': VERSION, 'costBps': 10, 'origin': 'FORWARD', 'asOf': day + 'T15:00',
                 'computedAt': day + 'T' + time, 'continuation': extra}
        job = {'phase': 'PREDICT', 'signalDate': day, 'mode': 'AFTER_CLOSE_HOLDING', 'cutoff': '15:00',
               'finishedAt': day + 'T' + time, 'shadowStudy': study, 'startedAt': day + 'T15:15'}
        db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (day + '|HOLDING|' + code, json.dumps(job)))
    result = frozen(db, datetime(2026, 12, 11))[day, '15:00']
    assert result['continuation']['direction']['rows'] == [{'code': 'a'}, {'code': 'b'}]
    db.close()


def test_supplement_preserves_baseline_and_does_not_read_live_labels(monkeypatch):
    fitted = model.train(sample_panel(), '2026-12-01', False)
    monkeypatch.setattr(evidence, 'weekly_model', lambda *args: (fitted, {}))
    def vector(db, decision, item, cost):
        if item['code'] == 'C':
            return None
        x = [0.] * len(FEATURES)
        x[14] = .05 if item['code'] == 'B' else -.05
        return x
    monkeypatch.setattr(evidence, 'vector', vector)
    live = [{'reportId': code, 'code': code, 'up': .6 if code == 'A' else .2, 'forecasts': {'10:00': {'LOCAL': i}}}
            for i, code in enumerate('ABC')]
    first = evidence.predict(None, datetime(2026, 12, 10, 14, 45), live, 20)
    a, b, c = first['direction']['rows']
    assert a['watch'] and not a['supplement'] and a['calibrated'] < .5
    assert b['watch'] and b['supplement']
    assert c['fallback'] and not c['watch'] and c['calibrated'] == .2
    for item in live:
        item['labels'] = {DIRECTION: ('2026-12-11', 1)}
    assert evidence.predict(None, datetime(2026, 12, 10, 14, 45), live, 20) == first
    assert json.dumps(first, allow_nan=False)


def test_weekly_reader_matches_archive_across_chunk_boundaries_and_checks_trailer():
    panel = {'tradeRows': [{'target': 'OPEN'}, {'target': '10:00', 'blob': '中' * 45000}, {'target': 'CLOSE'}],
             'directionRows': [{'features': [0] * 140000, 'nested': {'note': '},{'}}],
             'contextRows': [{}] * 120000}
    raw = gzip.compress(json.dumps(panel, separators=(',', ':')).encode())
    assert evidence.training_panel(raw, False) == {'tradeRows': [panel['tradeRows'][1]],
                                                  'directionRows': panel['directionRows']}
    assert evidence.training_panel(raw, True) == {'tradeRows': [], 'directionRows': panel['directionRows']}
    assert evidence.training_panel(gzip.compress(json.dumps(panel).encode()), False) == panel
    with pytest.raises(EOFError):
        evidence.training_panel(raw[:-3], False)
