from datetime import date, datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import sqlite3

import pytest

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.overnight import continuation, morning_move, morning_postclose as study
from finscope_market_data.overnight import tail_calibration, v2_ranking
from finscope_market_data.overnight.return_distribution import digest
from test_overnight_automation import flow

spec = importlib.util.spec_from_file_location(
    'seal_morning_postclose', Path(__file__).parents[1] / 'scripts/seal_morning_postclose.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
SIGNAL = date(2026, 9, 10)
NOW = datetime(2026, 9, 10, 16)
NEXT = datetime(2026, 9, 11, 9, 15)
BASE = [.9, .8, .7, .52, .49, .42, .32, .29, .21, .17]


def inputs(cut, short=False):
    values = []
    days = study._history(SIGNAL)
    for day in days[-7:] if short else days:
        stamps = ('09:35', '10:00')
        if day >= days[-7]:
            stamps = study.engine.expected_times(cut if day == SIGNAL else '15:00')
        for stamp in stamps:
            values.append(study.MinuteBar(ended_at=f'{day}T{stamp}', open=10., high=10.1,
                                          low=9.9, close=10.01, amount=2000.))
    data = [r.model_dump(mode='json') for r in values]
    x = study.direction_dataset.direction_features(study.engine.group_bars(values), SIGNAL, cut, '0')
    return json.dumps(data), study.engine.input_fingerprint(data), x


def publish(auto, cut='14:45', *, cost=20, probs=None, damage=None):
    decision = datetime.fromisoformat(f'{SIGNAL}T{cut}')
    day, at = str(SIGNAL), decision.isoformat()
    job = auto.store.claim(f'{SIGNAL}|TAIL|{cut}', decision,
                           dict(phase='PREDICT', signalDate=day, cutoff=cut, mode='TAIL_ENTRY'))
    stamp = (decision + timedelta(seconds=5)).isoformat()
    rows, results = [], []
    history = [inputs(cut), inputs(cut, True)]
    with auto.service.store.connect() as db:
        for i, p in enumerate(probs or BASE):
            code = f'6000{i:02}.SH'
            raw, fingerprint, features = history[int(i == 0)]
            name = f'{SIGNAL}-{cut}-{code}'
            request = dict(mode='TAIL_ENTRY', instrumentCode=code, signalDate=day, cutoff=cut, costBps=cost)
            report = dict(**request, id=name, request=request, targetDate='2026-09-11', evidenceKind='FORWARD',
                          dataThrough=at, generatedAt=stamp, inputFingerprint=fingerprint,
                          jointResearch=dict(cohort='AUTOMATIC', continuationFeatures=features))
            db.execute('INSERT INTO overnight_prediction VALUES(?,?,?,?,?)',
                       (name, name, stamp, json.dumps(report), raw))
            rows.append(dict(code=code, reportId=name, probability=p, p10=-.01, median=0., p90=.01))
            results.append(dict(instrumentCode=code, reportId=name, costBps=cost, evidenceKind='FORWARD'))
    cal = dict(version=tail_calibration.VERSION, costBps=cost, asOf=at, through=day+'T10:05:00',
               rows=[dict(code=r['code'], reportId=r['reportId']) for r in rows])
    cal['fingerprint'] = digest(cal)
    prior = dict(createdAt='2026-09-06T10:00:00', labelsThrough='2026-09-04T15:00:00',
                 artifactId='weekly', profile=f'TAIL_ENTRY|{cut}|{cost}')
    move = dict(**prior, version=morning_move.VERSION, asOf=at, calibrationId=cal['fingerprint'], target='10:00',
                trainingDays=90, trainingThrough='2026-07-01', calibrationDays=continuation.CALIBRATION_DAYS,
                calibrationStart='2026-07-02', calibrationThrough='2026-09-03', baseUp=.55, slope=.4,
                control=dict(p10=-.01, p90=.01), rows=rows)
    move['fingerprint'] = digest(move)
    value = dict(version=v2_ranking.VERSION, origin='FORWARD', asOf=at, costBps=cost, tailCalibration=cal,
                 computedAt=(decision + timedelta(seconds=20)).isoformat(), morningMove=move,
                 continuation=dict(**prior, version=continuation.VERSION))
    result = dict(results=results, status='COMPLETED', shadowStudy=value,
                  snapshotAt=(decision - timedelta(minutes=3)).isoformat())
    if damage:
        damage(result)
    auto.store.finish(job, decision + timedelta(seconds=25), **result)


def prepared(auto):
    with auto.service.store.connect() as db:
        return study.prepare(db, SIGNAL, lambda: NOW)


def set_time(path, instant):
    stamp = int(local(instant).timestamp()) * 1_000_000_000
    os.utime(path, ns=(stamp, stamp))


def registration(auto):
    value = prepared(auto)
    path = study.save(auto.service.store.path, value, lambda: NOW)
    set_time(path, NOW)
    return value, path


def test_single_cut_keeps_every_forecast_and_short_histories_without_reading_outcomes(flow, monkeypatch):
    auto, *_ = flow
    publish(auto)
    database = auto.service.store.path
    monkeypatch.setattr(cli, 'now', lambda: NOW)
    path, value = cli.seal(database, SIGNAL)
    assert value['origin'] == 'POST_CLOSE' and not value['eligible']
    assert value['windows']['14:30']['status'] == 'ABSENT'
    assert value['targetDate'] == '2026-09-11' and value['sealedAt'] == NOW.isoformat()
    rows = value['rows']
    assert [r['base'] for r in rows] == BASE and [r['pooled'] for r in rows] == study.morning_pool.probabilities(BASE)
    assert rows[0]['observations'] == 7 and rows[0]['profile'] is None and rows[0]['ranked'] == BASE[0]
    assert rows[1]['observations'] == 60 and rows[1]['profile'] is not None
    assert sorted(r['ranked'] for r in rows) == sorted(BASE)
    set_time(path, NOW)
    with auto.service.store.connect() as db:
        assert study.load(db, database, SIGNAL, NEXT) == value
        db.set_authorizer(cli._inputs_only)
        for table in ['overnight_minute', 'overnight_outcome', 'overnight_historical_minute']:
            with pytest.raises(sqlite3.DatabaseError):
                db.execute(f'SELECT * FROM {table}')
    with pytest.raises(FileExistsError):
        cli.seal(database, SIGNAL)
    assert json.loads(path.read_text()) == value


def test_shrink_full_lists_then_take_latest_forecast(flow):
    auto, *_ = flow
    publish(auto, '14:30')
    publish(auto, '14:45', probs=BASE[4:])
    value = prepared(auto)
    assert len(value['rows']) == len(BASE)
    assert [r['cutoff'] for r in value['rows']] == ['14:45'] * 6 + ['14:30'] * 4
    assert value['rows'][0]['pooled'] == study.morning_pool.probabilities(BASE[4:])[0]
    assert value['rows'][-1]['pooled'] == study.morning_pool.probabilities(BASE)[-1]


def test_cannot_select_a_cost_or_drop_one_invalid_source(flow):
    auto, *_ = flow
    publish(auto, '14:30')
    publish(auto, cost=30)
    with pytest.raises(ValueError, match='different forecast costs'):
        prepared(auto)


@pytest.mark.parametrize('damage', [
    lambda v: v['shadowStudy'].update(origin='REPLAY'),
    lambda v: v['shadowStudy']['morningMove']['rows'][0].update(probability=.25),
    lambda v: v['shadowStudy']['tailCalibration'].update(through='2026-09-10T14:50:00'),
    lambda v: v.update(snapshotAt='2026-09-10T14:45:01'),
    lambda v: v['results'].pop(),
])
def test_unverified_jobs_never_contribute_to_the_comparison(flow, damage):
    auto, *_ = flow
    publish(auto, damage=damage)
    with pytest.raises(ValueError):
        prepared(auto)


def test_refuse_future_and_changed_artifacts_even_with_a_new_fingerprint(flow):
    auto, *_ = flow
    publish(auto)
    database = auto.service.store.path
    value, path = registration(auto)
    with auto.service.store.connect() as db:
        with pytest.raises(ValueError):
            study.load(db, database, SIGNAL, NOW)
        set_time(path, NEXT)
        with pytest.raises(ValueError):
            study.load(db, database, SIGNAL, NEXT + timedelta(hours=1))
        value['rows'][0]['base'] = .88
        value.pop('fingerprint')
        value['fingerprint'] = digest(value)
        path.write_text(json.dumps(value))
        set_time(path, NOW)
        with pytest.raises(ValueError):
            study.load(db, database, SIGNAL, NEXT, verify_inputs=False)


def test_timing_and_input_changes_fail_closed(flow):
    auto, *_ = flow
    publish(auto)
    assert study.window(date(2026, 12, 25))[1] == datetime(2026, 12, 28, 9, 15)
    with pytest.raises(ValueError):
        study.window(date(2026, 12, 26))
    with auto.service.store.connect() as db:
        for bad in [NOW - timedelta(minutes=61), NEXT, NEXT + timedelta(minutes=15)]:
            with pytest.raises(ValueError):
                study.prepare(db, SIGNAL, lambda: bad)
        ticks = iter([NOW, NEXT])
        with pytest.raises(ValueError):
            study.prepare(db, SIGNAL, ticks.__next__)
        with pytest.raises(ValueError):
            study.save(auto.service.store.path, prepared(auto), lambda: NEXT)
        value, path = registration(auto)
        db.execute("UPDATE overnight_prediction SET inputs='[]' WHERE id=?", (value['rows'][0]['reportId'],))
        with pytest.raises(ValueError):
            study.load(db, auto.service.store.path, SIGNAL, NEXT)
        assert path.exists()
