from contextlib import closing
from datetime import date, datetime, timedelta
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

from finscope_market_data.overnight import morning_rank_model as release, morning_rank_training as training
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
from test_overnight_morning_scan import CODES, DATES, synthetic


spec = importlib.util.spec_from_file_location(
    'prepare_morning_rank', Path(__file__).parents[1] / 'scripts/prepare_morning_rank.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
WEEK = date(2026, 6, 8)
NOW = datetime(2026, 6, 6, 9)
LAST = '2026-06-05'


def model_record():
    return dict(asOf=str(WEEK), first='2026-01-13', lower='2026-01-12', through=LAST,
                days=91, pairs=345, coefficients=[.01] * release.DIMENSION)


def version():
    source = dict(first='2026-01-05', last=LAST, asOf=NOW.isoformat(), scan='price', stocks=20, covered=20,
                  inputId='0' * 64, listsId='1' * 64, universeId='2' * 64, actionsId='3' * 64)
    obj = dict(version=release.VERSION, ranker=release.morning_pairwise.VERSION, eligible=False, model=model_record(),
               createdAt=(NOW + timedelta(minutes=1)).isoformat(), source=source)
    return {**obj, 'fingerprint': digest(obj)}


def insert_actions(db, code, stamp, days, end=LAST):
    item = dict(instrumentCode=code, status='COVERED', source=BaostockActionProvider.source, receivedAt=stamp,
                fromDate=DATES[0], throughDate=end, exDates=days)
    db.execute('INSERT INTO overnight_action_verification VALUES (?,?,?)', (code, stamp, json.dumps(item)))


def test_exclusions_survive_corrections_and_future_snapshots_do_not_count():
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE overnight_action_verification (code, received_at, payload)')
        insert_actions(db, CODES[0], '2026-06-05T02:00:00', ['2026-05-28'], '2026-06-04')
        insert_actions(db, CODES[0], '2026-06-06T01:00:00', [])
        insert_actions(db, CODES[1], NOW.isoformat(), [])
        coverage, _ = training.action_history(db, set(CODES), NOW)
        assert set(coverage) == {CODES[0]}
        assert not training.verified(coverage[CODES[0]], '2026-05-27', LAST)
        assert training.verified(coverage[CODES[0]], '2026-05-28', LAST)
        assert not training.verified(coverage[CODES[0]], '2026-05-28', str(WEEK))
        assert not training.verified(None, '2026-05-28', LAST)
        insert_actions(db, CODES[2], '2026-06-06T00:20:00', ['2026-06-08'])
        with pytest.raises(ValueError, match='coverage'):
            training.action_history(db, set(CODES), NOW)


def test_prepare_with_only_historical_coverage_and_publish_once(tmp_path, monkeypatch):
    path = tmp_path / 'research.db'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE overnight_action_verification (code, received_at, payload)')
        for code in CODES:
            insert_actions(db, code, '2026-06-06T00:00:00', [])
        db.commit()
    before = path.read_bytes()
    source = synthetic(DATES.index(LAST) + 1)
    missing = training.train(source, {}, WEEK)
    assert missing['days'] == 0 and 'coefficients' not in missing
    monkeypatch.setattr(training.morning_scan_panel, 'collect', lambda tape, dates, codes: source)
    value = training.prepare(path, CODES, date.fromisoformat(DATES[0]), lambda: NOW)
    assert value['source']['covered'] == len(CODES)
    assert value['model']['through'] == LAST and value['model']['days'] >= 60
    assert not value['eligible']
    assert path.read_bytes() == before
    assert release.load(path, WEEK) is None
    target = release.location(path, WEEK)
    cli.save(target, value)
    assert release.load(path, WEEK + timedelta(days=4)) == value
    assert release.load(path, WEEK + timedelta(days=7)) is None
    with pytest.raises(FileExistsError):
        cli.save(target, version())
    assert release.load(path, WEEK) == value
    with pytest.raises(ValueError, match='close'):
        training.prepare(path, CODES, date.fromisoformat(DATES[0]), lambda: datetime(2026, 6, 5, 15))
    with pytest.raises(ValueError, match='time window'):
        training.prepare(path, CODES, date.fromisoformat(DATES[0]), iter([NOW, datetime(2026, 6, 8)]).__next__)


def test_weekly_validation_checks_source_asof_training_window_and_coefficients():
    v = version()
    assert release.valid(v, WEEK)
    assert not release.valid(v, WEEK + timedelta(days=7))
    v['model']['coefficients'][0] = 0.
    assert not release.valid(v, WEEK)
    for parent, key, new in [('source', 'scan', 'volume'), ('source', 'asOf', '2026-06-05T14:59:59'),
                             ('model', 'days', 59), ('model', 'through', str(WEEK)), ('model', 'coefficients', [1.]),
                             ('model', 'asOf', LAST), (None, 'eligible', True), (None, 'createdAt', '2026-06-08T00:00')]:
        v = version()
        dst = v[parent] if parent else v
        dst[key] = new
        v.pop('fingerprint')
        v['fingerprint'] = digest(v)
        assert not release.valid(v, WEEK)
