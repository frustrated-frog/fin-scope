from copy import deepcopy
from datetime import date, datetime
import json
import sqlite3

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import continuation, regime_evidence as evidence, regime_model as model, regime_review
from finscope_market_data.overnight.direction_dataset import FEATURES
from finscope_market_data.overnight.v2_evaluation import frozen
from finscope_market_data.overnight.v2_evidence import DIRECTION
from finscope_market_data.overnight.v2_ranking import VERSION
from test_overnight_continuation import sample_panel


def training():
    panel = sample_panel()
    context = {}
    for i, r in enumerate(panel['directionRows']):
        r['actionsVerified'] = True
        previous = previous_session(date.fromisoformat(r['signalDate']))
        context[str(previous)] = {'count': 20, 'upShare': [.4, .5, .6][(i // 20) % 3]}
    return panel, context


def test_previous_session_market_excludes_today_incomplete_or_unknown_context():
    context = {'2026-09-30': {'count': 20, 'upShare': .4}, '2026-10-08': {'count': 20, 'upShare': .6}}
    assert model.market('2026-10-08', context)['regime'] == 'BROAD_DOWN'
    assert model.market('2026-10-09', context)['regime'] == 'BROAD_UP'
    context['2026-09-30']['count'] = 19
    assert not model.market('2026-10-08', context)
    assert not model.market('2026-10-12', context)
    assert not model.market('2027-01-04', context)


def test_weekly_selector_purges_labels_and_does_not_use_holdout_for_selection():
    panel, context = training()
    panel['directionRows'][0]['actionsVerified'] = False
    panel['directionRows'][-1]['actionAffected'] = True
    panel['tradeRows'][21]['features'] = [0] * len(FEATURES)
    fitted = model.train(panel, '2026-12-01', context, 'pool')
    for target, audit in fitted['audit'].items():
        assert audit['samples'] == (163 if target == 'up' else 162) * 20
        assert len(audit['folds']) == 3
        assert all(b['trainingThrough'] < b['start'] for b in audit['folds'])
        test = audit['holdout']
        assert test['samples'] == 400
        assert test['trainingThrough'] < test['start'] and audit['folds'][-1]['labelsThrough'] < test['start']
        assert sum(c['days'] for c in audit['choices'].values()) == 60
    for r in panel['directionRows'][-400:]:
        r['actualReturn'] = 1
    for r in panel['tradeRows'][-400:]:
        r['actualNetReturn'] = -.02
    changed = model.train(panel, '2026-12-01', context, 'pool')
    for target, audit in changed['audit'].items():
        assert audit['choices'] == fitted['audit'][target]['choices']
        assert audit['holdout']['brier'] != fitted['audit'][target]['holdout']['brier']
    assert model.train(panel, '2026-06-01', context, 'pool') is None
    assert model.train(panel, '2026-12-01', {}, 'pool') is None


def test_duplicate_trade_rejected_and_missing_loss_does_not_disable_direction():
    panel, context = training()
    panel['tradeRows'].append(panel['tradeRows'][0])
    with pytest.raises(ValueError, match='Duplicate net'):
        model.train(panel, '2026-12-01', context, 'pool')
    panel['tradeRows'] = []
    result = model.train(panel, '2026-12-01', context, 'pool')
    assert list(result['audit']) == ['up']
    assert continuation.samples(panel, '2026-12-01', True) is not None


def test_selector_can_switch_but_keeps_long_for_ties_or_thin_states():
    scores = [{'regime': 'BROAD_UP', 'long': .22, 'recent': .15, 'state': .20}] * 20
    scores += [{'regime': 'BROAD_DOWN', 'long': .20, 'recent': .25, 'state': .10}] * 20
    scores += [{'regime': 'MIXED', 'long': .20, 'recent': .01, 'state': .10}] * 7
    choices = model.select(scores)
    assert [choices[k]['selected'] for k in model.STATES] == ['recent', 'long', 'state']
    assert model.select([dict(s, long=.2, recent=.2, state=.2) for s in scores])['BROAD_DOWN']['selected'] == 'long'


@pytest.fixture()
def release():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_joint_artifact(id,profile_key,created_at,labels_through,payload)')
    db.execute('CREATE TABLE overnight_prediction(id,payload)')
    source = {'artifactId': 'week', 'createdAt': '2026-12-06', 'labelsThrough': '2026-12-04',
              'profile': 'TAIL_ENTRY|14:45|20'}
    tape = {'universeFingerprint': 'pool', 'context': {'2026-12-09': {'count': 105, 'upShare': .6}}}
    db.execute("INSERT INTO overnight_joint_artifact VALUES ('a',?,'2026-12-10T08:00','2026-12-09',?)",
               (source['profile'], json.dumps(tape)))
    report = {'jointResearch': {'artifactId': 'a', 'contextDate': '2026-12-09'}}
    db.execute("INSERT INTO overnight_prediction VALUES ('id',?)", (json.dumps(report),))
    panel, context = training()
    fitted = model.train(panel, source['labelsThrough'], context, 'pool')
    yield db, datetime(2026, 12, 10, 14, 45), fitted, source
    db.close()


def test_context_checks_pool_clock_and_release_time(release):
    db, decision, _, source = release
    assert evidence.context(db, decision, 'id', source['profile'], 'pool')['count'] == 105
    assert not evidence.context(db, decision, 'id', source['profile'], 'other')
    assert not evidence.context(db, decision, 'id', 'TAIL_ENTRY|14:30|20', 'pool')
    db.execute("UPDATE overnight_joint_artifact SET created_at='2026-12-10T14:45:00'")
    assert not evidence.context(db, decision, 'id', source['profile'], 'pool')


def test_immutable_rows_exact_pairing_and_aligned_outcomes(release):
    db, decision, fitted, source = release
    rows = [{'code': code, 'reportId': identifier, 'costBps': 20, 'up': .35, 'labels': {}}
            for code, identifier in [('A', 'id'), ('B', 'missing')]]
    vectors = {'id': [0.] * len(FEATURES)}
    value = evidence.predict(db, decision, rows, vectors, fitted, source)
    rows[0]['labels'] = {DIRECTION: ('2026-12-11T15:00', 1), '10:00': ('2026-12-11T10:05', -.02)}
    assert value == evidence.predict(db, decision, rows, vectors, fitted, source)
    assert value['rows'][1]['missing'] == 'FEATURES'
    assert evidence.valid(value, ('2026-12-10', '14:45'))
    db.execute('DELETE FROM overnight_joint_artifact')
    entry = {'study': {'regime': value}, 'day': '2026-12-10', 'cutoff': '14:45'}
    regime_review.attach(entry, rows)
    assert not entry['regimeReview']['loss']
    record = {'reportId': 'id', 'code': 'A', 'loss': .3}
    entry['distributionReview'] = {'targets': {'10:00': {'records': [record]}}}
    regime_review.attach(entry, rows)
    result = regime_review.summarize([entry])['profiles'][0]
    assert result['verified'] == 1 and result['total'] == 2
    assert result['groups'][0]['loss']['brier']['original'] == pytest.approx(.49)
    assert result['groups'][1]['up']['actual'] == 1
    assert result['groups'][2]['up']['days'] == 0
    with pytest.raises(ValueError, match='Incomplete'):
        regime_review.attach(entry, rows + [{**rows[1], 'reportId': 'unknown'}])
    with pytest.raises(ValueError, match='Invalid'):
        regime_review.attach(entry, [{**r, 'costBps': 10} for r in rows])
    value['rows'][0]['loss']['adaptive'] += .01
    assert not evidence.valid(value, ('2026-12-10', '14:45'))


def test_holdings_combine_once_and_reject_late_forecasts(release):
    db, _, fitted, source = release
    db.execute('CREATE TABLE overnight_automation_job(key,payload)')
    source['profile'] = 'AFTER_CLOSE_HOLDING|15:00|10'
    db.execute('UPDATE overnight_joint_artifact SET profile_key=?', (source['profile'],))
    decision = datetime(2026, 12, 10, 15)
    day = '2026-12-10'
    rows = []
    for i, stamp in enumerate(['15:05', '15:14', '18:00']):
        identifier = str(i)
        db.execute("INSERT INTO overnight_prediction SELECT ?,payload FROM overnight_prediction WHERE id='id'",
                   (identifier,))
        row = {'code': identifier, 'reportId': identifier, 'costBps': 10, 'up': .2, 'labels': {}}
        rows.append(row)
        value = evidence.predict(db, decision, [row], {identifier: [0.] * len(FEATURES)}, fitted, source)
        study = {'version': VERSION, 'origin': 'FORWARD', 'asOf': decision.isoformat(),
                 'computedAt': day + 'T' + stamp, 'regime': value}
        job = {'phase': 'PREDICT', 'signalDate': day, 'mode': 'AFTER_CLOSE_HOLDING', 'cutoff': '15:00',
               'finishedAt': day + 'T' + stamp, 'shadowStudy': study, 'startedAt': day + 'T15:02'}
        db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (day + '|HOLDING|' + identifier, json.dumps(job)))
    result = frozen(db, datetime(2026, 12, 11))[day, '15:00']
    entry = {'day': day, 'cutoff': '15:00', 'study': result}
    regime_review.attach(entry, rows)
    assert entry['regimeReview']['verified'] == 2
    assert 'top' not in regime_review.summarize([entry])['profiles'][0]
    result['holdingRegimes'].append(deepcopy(result['holdingRegimes'][0]))
    with pytest.raises(ValueError, match='cohort'):
        regime_review.attach(entry, rows)


def test_ranking_locks_unverified_slots_and_does_not_backfill_missing_prices():
    rows = [{'code': str(i), 'reportId': str(i), 'up': .8 - i / 10, 'labels': {'10:00': ('t', .01)}}
            for i in range(6)]
    estimates = {str(i): {'up': {'long': i / 10, 'adaptive': i / 10}} for i in range(6)}
    estimates['1'] = {}
    rows[5]['priorOnly'] = True
    rows[4]['labels'] = {}
    result = regime_review.top_three(rows, estimates)
    assert result['lists']['adaptive'] == ['4', '1', '3']
    assert result['missing'] == ['4'] and 'metrics' not in result
