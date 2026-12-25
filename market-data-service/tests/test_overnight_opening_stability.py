import importlib.util
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from finscope_market_data.overnight.models import MinuteBar

spec = importlib.util.spec_from_file_location(
    'opening_stability', Path(__file__).parents[1] / 'scripts/evaluate_opening_stability.py')
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)

blend_spec = importlib.util.spec_from_file_location(
    'opening_blend', Path(__file__).parents[1] / 'scripts/evaluate_opening_blend.py')
blend = importlib.util.module_from_spec(blend_spec)
blend_spec.loader.exec_module(blend)

CODES = [f'60000{i}.SH' for i in range(6)]


def add(db, day, code, stamp, close):
    bar = MinuteBar(ended_at=f'{day}T{stamp}', open=10., high=max(10.02, close),
                    low=min(9.99, close), close=close, amount=1.e7)
    db.execute('INSERT INTO overnight_effective_minute VALUES(?,?,?)',
               (code, bar.ended_at.isoformat(), bar.model_dump_json()))


def test_monthly_control_uses_only_prior_days_and_keeps_unsettled_quotes():
    last = date(2026, 12, 1)
    dates = study.sessions(date(2026, 10, 1), last)[-22:]
    first = date.fromisoformat(dates[-2])
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE overnight_effective_minute(code,ended_at,payload)')
        for day in dates:
            for i, code in enumerate(CODES):
                if day != dates[-1] or i != 1:
                    add(db, day, code, '09:35', 10.)
                if day != dates[-2] or i:
                    add(db, day, code, '10:00', 10.2 if i < 3 else 9.9)
        report = study.evaluate(db, CODES, first, last)
        assert report['eligible'] is False
        assert report['noModel'] == 0
        assert report['missingOpening'] == report['missingExit'] == 1
        assert report['summary']['samples'] == 10
        assert [m['samples'] for m in report['months'].values()] == [5, 5]
        one, two = report['windows']
        assert one['rows'][0]['move'] is None
        assert one['model']['through'] == two['model']['through'] == dates[-3]
        assert one['flat']['upRate'] == .5
        assert one['rows'][0]['flat'] < one['rows'][0]['gap']
        add(db, dates[-2], CODES[0], '10:00', 10.5)
        updated = study.evaluate(db, CODES[::-1], first, last)
        earlier, later = updated['windows']
        assert earlier['model'] == one['model']
        for key in ('gap', 'flat'):
            assert [r[key] for r in earlier['rows']] == [r[key] for r in one['rows']]
        assert later['model']['through'] == dates[-2]
        assert updated['missingExit'] == 0 and updated['summary']['samples'] == 11
        assert study.evaluate(db, CODES, first, last) == updated
        early = study.evaluate(db, CODES, date.fromisoformat(dates[0]), date.fromisoformat(dates[1]))
        assert early['noModel'] == 12 and early['skipped'][0]['reason'] == 'NO_MODEL'
        db.execute('DELETE FROM overnight_effective_minute')
        empty = study.evaluate(db, CODES, first, last)
        assert empty['missingOpening'] == 12 and empty['skipped'][0]['reason'] == 'NO_OPENING'
        assert empty['summary']['samples'] == empty['noModel'] == empty['missingExit'] == 0


def test_duplicate_or_invalid_windows_cannot_be_scored():
    day = date(2026, 10, 8)
    with pytest.raises(ValueError):
        study.evaluate(None, CODES + CODES[:1], day, day)
    with pytest.raises(ValueError):
        study.evaluate(None, CODES, day, date(2026, 9, 30))
    assert study.score([]) == {'days': 0, 'samples': 0}


def test_warmup_includes_first_unscored_dates_and_preserves_missing_prices(monkeypatch):
    first, last = date(2026, 1, 5), date(2026, 1, 7)
    monkeypatch.setattr(study, 'forecast', lambda *_: pytest.fail('Warmup must not fit the control'))
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE overnight_effective_minute(code,ended_at,payload)')
        for day in ('2026-01-05', '2026-01-06', '2026-01-08'):
            for i, code in enumerate(CODES):
                add(db, day, code, '09:35', 10.)
                if i or day != '2026-01-06':
                    add(db, day, code, '10:00', 10.2 if i < 3 else 9.9)
        data = study.evaluate(db, CODES[::-1], first, last, warmup_only=True)
    assert not data['eligible'] and data['origin'] == study.opening_archive.WARMUP
    assert data['summary'] == {'trainingDays': 1, 'trainingSamples': 6}
    assert data['missingOpening'] == 6 and data['missingExit'] == 1
    assert data['skipped'] == [{'day': '2026-01-07', 'reason': 'NO_OPENING'}]
    one, two = data['windows']
    assert 'model' not in one and set(one['rows'][0]) == {'code', 'bar', 'move'}
    assert one['rows'][0]['move'] == pytest.approx(.02) and two['rows'][0]['move'] is None
    testing = archive(['2026-01-08'])
    assert blend.evaluate(data, [testing])['periods'][0]['summary']['unscored'] == 1
    with pytest.raises(ValueError, match='same version'):
        blend.evaluate(data, [data])


def test_baselines_reset_each_day_and_missing_labels_have_no_rank():
    def row(code, prob, revised, move):
        return {'code': code, 'gap': prob, 'flat': revised, 'move': move}

    result = study.score([{'rows': [row('a', .61, .49, 0.), row('b', .6, .55, .01), row('c', .8, .7, None)]},
                          {'rows': [row('d', .7, .4, -.02)]}])
    assert result['samples'] == 3 and result['allNonUp'] == 2
    assert result['gapCorrect'] == result['sameCountCorrect'] == 1
    assert result['flatCorrect'] == 3 and result['blockedFalseAlarms'] == 2
    assert result['withoutBestVsGap'] == 1 and result['withoutBestVsSameCount'] == 0


def archive(days):
    windows = []
    for day in days:
        rows = []
        for i, code in enumerate(CODES):
            bar = MinuteBar(ended_at=f'{day}T09:35:00', open=10., high=10.1, low=9.99,
                            close=10. + .01 * i, amount=1.e7)
            rows.append({'code': code, 'bar': bar.model_dump(mode='json'), 'move': .01 if i % 2 else 0.})
        windows.append({'day': day, 'rows': rows})
    return {'origin': 'FIRST_BAR_GAP_CONTROL', 'version': study.opening_flat.VERSION, 'codes': CODES,
            'first': days[0], 'last': days[-1], 'windows': windows, 'skipped': []}


def test_blend_replay_predicts_before_matching_labels_and_keeps_prior_periods(monkeypatch):
    days = study.sessions(date(2026, 1, 1), date(2026, 7, 1))[-82:]
    warmup = archive(days[:-2])
    first, last = archive(days[-2:-1]), archive(days[-1:])
    seen = []
    predict = blend.model.predict

    def record(fitted, bar):
        result = predict(fitted, bar)
        seen.append((fitted['through'], bar.ended_at, result))
        return result

    monkeypatch.setattr(blend.model, 'predict', record)
    report = blend.evaluate(warmup, [first, last])
    assert not report['eligible'] and not report['corporateActionScreened']
    earlier, later = report['periods']
    assert earlier['summary']['samples'] == later['summary']['samples'] == 6
    assert earlier['days'][0]['through'] == days[-3] and later['days'][0]['through'] == days[-2]
    assert earlier['summary']['gainWithoutBest'] is None
    before = seen[:6]
    seen.clear()
    first['windows'][0]['rows'][0]['move'] = None
    revised = blend.evaluate(warmup, [first, last])['periods']
    assert seen[:6] == before
    assert revised[0]['summary']['samples'] == 5 and revised[0]['days'][0]['missingExit'] == 1
    assert revised[1]['days'][0]['through'] == days[-3]
    assert blend.evaluate(archive(days[-3:-2]), [first])['periods'][0]['summary']['unscored'] == 1


def test_blend_replay_rejects_overlaps_changed_universe_duplicates_and_invalid_inputs():
    warmup = archive(['2026-06-01'])
    test = archive(['2026-06-02'])
    with pytest.raises(ValueError, match='non-overlapping'):
        blend.evaluate(warmup, [test, test])
    with pytest.raises(ValueError, match='same version and universe'):
        blend.evaluate(warmup, [{**test, 'codes': CODES[:-1]}])
    rows = test['windows'][0]['rows']
    rows.append(rows[0])
    with pytest.raises(ValueError, match='duplicate'):
        blend.evaluate(warmup, [test])
    rows.pop()
    rows[0]['move'] = float('nan')
    with pytest.raises(ValueError, match='return'):
        blend.evaluate(warmup, [test])
    rows[0]['bar']['ended_at'] = '2026-06-02T10:00:00'
    with pytest.raises(ValueError, match='first bar'):
        blend.evaluate(warmup, [test])
