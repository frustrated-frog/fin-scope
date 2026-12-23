import json
from datetime import date, datetime
from statistics import NormalDist
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import holding_direction as model, holding_review, service
from finscope_market_data.overnight.models import OvernightRequest
from finscope_market_data.overnight.store import OvernightStore


def report():
    day = date(2026, 12, 21)
    checks = []
    for i in range(60):
        day = previous_session(day)
        checks.append({'signalDate': str(day), 'actual': .01 if i % 2 else -.01})
    close = {'target': 'CLOSE', 'validation': checks,
             'joint': {'status': 'AVAILABLE', 'artifactId': 'A', 'expectedNetReturn': -.002},
             'factorForecast': {'status': 'RESEARCH', 'expectedNetReturn': .001}}
    return {'signalDate': '2026-12-22', 'targetDate': '2026-12-23', 'generatedAt': '2026-12-22T15:14:00',
            'mode': 'AFTER_CLOSE_HOLDING', 'cutoff': '15:00', 'entryRule': 'EXISTING_POSITION_CLOSE_REFERENCE',
            'referencePrice': 20., 'dataThrough': '2026-12-22T15:00:00', 'costBps': 10,
            'evidenceKind': 'FORWARD', 'instrumentCode': '605058.SH', 'modelVersion': 'test',
            'jointResearch': {'cohort': 'AUTOMATIC', 'artifactId': 'A', 'trainedAt': '2026-12-22T12:00:00',
                              'dailyInputs': {'status': 'AVAILABLE', 'day': '2026-12-21',
                                              'asOf': '2026-12-22T15:11:00'}},
            'closeDirection': {'target': model.TARGET, 'selectedModel': 'SHAPE_TREE', 'upProbability': .35,
                               'referencePrice': 20., 'referenceAt': '2026-12-22T15:00:00'},
            'targets': [{'target': 'OPEN', 'factorForecast': {'status': 'RESEARCH', 'expectedNetReturn': -.2}},
                        close], 'status': 'WATCH', 'warnings': []}


def test_same_close_estimates_undo_fee_once_and_ignore_late_sources():
    data = report()
    estimate = model.predict(data)
    assert estimate['expectedMove'] == pytest.approx(.0005)
    assert estimate['upProbability'] == pytest.approx(NormalDist().cdf(.05))
    assert data['closeDirection']['upProbability'] == .35
    data['jointResearch']['dailyInputs']['asOf'] = '2026-12-22T15:15:00'
    assert model.predict(data)['expectedMove'] == pytest.approx(-.001)
    data['jointResearch']['trainedAt'] = data['dataThrough']
    fallback = model.predict(data)
    assert fallback['reason'] == 'NO_ESTIMATE' and fallback['upProbability'] == .35
    data['jointResearch']['dailyInputs']['asOf'] = data['generatedAt']
    assert model.predict(data)['netEstimates'] == {'DAILY_MINUTE': .001}


def test_invalid_reference_prior_and_immature_validation():
    data = report()
    assert not model.predict({**data, 'referencePrice': 21.})
    assert not model.predict({**data, 'mode': 'TAIL_ENTRY'})
    assert not model.predict({**data, 'evidenceKind': 'RETROSPECTIVE'})
    checks = data['targets'][-1]['validation']
    checks[0]['signalDate'] = '2026-12-21'
    assert model.predict(data)['reason'] == 'NO_SCALE'
    checks[0] = checks[1]
    assert model.predict(data)['reason'] == 'NO_SCALE'
    data['closeDirection']['selectedModel'] = 'PRIOR'
    assert not model.predict(data)


def test_automatic_freeze_first_outcome_and_strict_forward_comparison(tmp_path, monkeypatch):
    store = OvernightStore(tmp_path / 'test.db')
    provider = SimpleNamespace(source='TEST', fetch=lambda *_: [])
    monkeypatch.setattr(service, 'predict', lambda *_: report())

    def attach(data, request, bars):
        data['jointResearch'].update(report()['jointResearch'])

    worker = service.OvernightService(store, provider, lambda: datetime(2026, 12, 22, 15, 14),
                                      joint=SimpleNamespace(attach=attach))
    req = OvernightRequest(instrumentCode='605058.SH', signalDate='2026-12-22', mode='AFTER_CLOSE_HOLDING',
                           cutoff='15:00', costBps=10, costBasis=21, quantity=100, positionOpenedOn='2026-01-05')
    data = worker.generate(req, settle_cached=False, cohort='AUTOMATIC')
    assert data[model.KEY] == model.predict(data)
    assert data[model.KEY]['status'] == 'SHADOW'
    job = {'key': '2026-12-22|HOLDING|605058.SH|1', 'phase': 'PREDICT', 'mode': req.mode,
           'cutoff': req.cutoff, 'signalDate': data['signalDate'], 'startedAt': '2026-12-22T15:11:00',
           'finishedAt': '2026-12-22T15:15:00',
           'results': [{'instrumentCode': req.instrument_code, 'reportId': data['id'], 'evidenceKind': 'FORWARD'}]}
    with store.connect() as db:
        db.execute('CREATE TABLE overnight_automation_job(key,payload)')
        db.execute('INSERT INTO overnight_automation_job VALUES(?,?)', (job['key'], json.dumps(job)))
        for stamp, price in [('15:01', 21.), ('15:02', 19.)]:
            outcome = {'status': 'SETTLED', 'actualUp': price > 20, 'referenceAt': data['dataThrough'],
                       'referencePrice': 20., 'targetClose': price, 'exitAt': '2026-12-23T15:00:00'}
            db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)',
                       (data['id'], f'2026-12-23T{stamp}:00', json.dumps({'closeDirection': outcome})))
        assert holding_review.evaluate(db, datetime(2026, 12, 23, 15, 1))['skipped'] == {'PENDING': 1}
        now = datetime(2026, 12, 23, 16)
        result = holding_review.evaluate(db, now)['overall']
        assert result['samples'] == 1 and result['candidate']['hits'] == 1 and result['original']['misses'] == 1
        assert result['gainWithoutBest'] is None
        data[model.KEY]['upProbability'] = .99
        db.execute('UPDATE overnight_prediction SET payload=?', (json.dumps(data),))
        assert holding_review.evaluate(db, now)['skipped'] == {'INVALID_FORECAST': 1}
        del data[model.KEY]
        db.execute('UPDATE overnight_prediction SET payload=?', (json.dumps(data),))
        assert holding_review.evaluate(db, now)['skipped'] == {'NOT_FROZEN': 1}
        assert holding_review.evaluate(db, now, replay=True)['overall'] == result


def test_fallback_counts_and_no_single_day_gain():
    rows = [{'day': '2026-12-21', 'incumbentProbability': .4, 'upProbability': .5, 'actualUp': True},
            {'day': '2026-12-22', 'incumbentProbability': .6, 'upProbability': .6, 'actualUp': False}]
    scores = holding_review.summarize(rows)
    assert scores['gainWithoutBest'] == 0
    assert scores['candidate']['falseAlarms'] == scores['candidate']['hits'] == 1
