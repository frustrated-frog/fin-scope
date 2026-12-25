import importlib.util
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_flat, opening_gap, opening_transfer as transfer
from finscope_market_data.overnight import opening_transfer_metrics as metrics
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest

spec = importlib.util.spec_from_file_location(
    'opening_transfer_cli', Path(__file__).parents[1] / 'scripts/evaluate_opening_transfer.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def panel():
    day = date(2026, 12, 25)
    windows = []
    codes = [f'60000{i}.SH' for i in range(8)]
    for n in range(83):
        quotes = []
        for i, code in enumerate(codes):
            bar = MinuteBar(ended_at=f'{day}T09:35', open=10.2, high=11., low=9.9,
                            close=10. + .08 * i, amount=1.e7 + (i + 1) * (n + 1) ** 2 * 100)
            quotes.append({'code': code, 'bar': bar.model_dump(mode='json'), 'move': (i - 4) / 100})
        prices = {code: [10., 10.] for code in codes}
        prior = previous_session(day)
        gap = {'version': opening_gap.VERSION, 'cohortId': str(n), 'session': str(prior),
               'references': prices, 'referenceId': digest(prices)}
        windows.append({'day': str(day), 'model': {'trainingId': str(n)}, 'gap': gap, 'rows': quotes})
        day = prior
    windows.reverse()

    def series(group):
        return {'origin': 'FIRST_BAR_GAP_CONTROL', 'version': opening_flat.VERSION, 'codes': codes,
                'first': group[0]['day'], 'last': group[-1]['day'], 'windows': group, 'skipped': []}

    current = series(windows[-2:-1])
    earlier = deepcopy(current)
    earlier['windows'][0]['rows'][0]['move'] = None
    current['windows'][0]['rows'][1]['move'] = None
    return series(windows[:-3]), series(windows[-3:-2]), earlier, current, series(windows[-1:])


def test_refreshed_coverage_and_target_cannot_leak_into_predictions_or_quota():
    data = panel()
    report = transfer.replay(*data)
    assert report['revisions']['earlier'] == 7
    assert report['revisions']['unmatched'] == 1
    summary = metrics.summarize([report])[1]['move']
    assert (summary['existing']['samples'], summary['additional']['samples']) == (6, 1)
    assert summary['ranks']['shapeRank']['selected'] == 2

    def predictions(group):
        return [{k: v for k, v in r.items() if k not in ('move', 'priceMove', 'known')}
                for r in group['periods'][1]['days'][0]['rows']]

    data[2]['windows'][0]['rows'].clear()
    data[3]['windows'][0]['rows'][-1]['move'] = -.04
    revised = transfer.replay(*data)
    assert predictions(revised) == predictions(report)
    assert revised['periods'][2]['days'][0]['trainingId'] != report['periods'][2]['days'][0]['trainingId']
    assert metrics.summarize([revised])[1]['move']['additional']['samples'] == 7
    with pytest.raises(ValueError, match='Overlapping'):
        metrics.summarize([report, revised])


def test_one_price_evidence_bound_to_first_bar_and_not_used_for_training(tmp_path):
    data = panel()
    window = data[3]['windows'][0]
    day = window['day']
    first = window['rows'][1]
    paths = []
    for i, item in enumerate(data):
        path = tmp_path / f'{i}.json'
        path.write_text(json.dumps(item))
        paths.append(path)
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE overnight_effective_minute(code,ended_at,payload)')
        target = MinuteBar(ended_at=f'{day}T10:00', open=11., high=11., low=11., close=11., amount=1000)
        for bar in [first['bar'], target.model_dump(mode='json')]:
            db.execute('INSERT INTO overnight_effective_minute VALUES(?,?,?)',
                       (first['code'], bar['ended_at'], json.dumps(bar)))
        report = cli.evaluate([paths], db=db)
        db.execute("UPDATE overnight_effective_minute SET payload=json_set(payload,'$.amount',10)"
                   " WHERE ended_at LIKE '%09:35:00'")
        changed = cli.evaluate([paths], db=db)
        assert not changed['groups'][0]['prices']
    assert not report['eligible'] and not report['corporateActionScreened']
    result = report['periods'][1]
    assert result['move']['samples'] == 7 and result['priceMove']['samples'] == 8
    assert result['priceMove']['allUp'] == result['move']['allUp'] + 1
    assert report['groups'][0]['periods'][2] == changed['groups'][0]['periods'][2]
    assert cli.evaluate([paths], evidence=json.loads(json.dumps(report))) == report
    group, = report['groups']
    group['prices'][0]['bar']['amount'] = 0
    with pytest.raises(ValueError, match='Changed archive'):
        cli.evaluate([paths], evidence=report)
    group['priceId'] = digest(group['prices'])
    with pytest.raises(ValueError, match='Invalid one-price'):
        cli.evaluate([paths], evidence=report)
    with pytest.raises(ValueError, match='Duplicate price'):
        transfer.replay(*data, marks=group['prices'] * 2)


def test_archives_must_match_dates_and_authenticate_prior_prices():
    data = panel()
    with pytest.raises(ValueError, match='identical'):
        transfer.replay(*data[:3], data[-1])
    data[3]['windows'][0]['gap']['session'] = data[3]['first']
    with pytest.raises(ValueError, match='previous session'):
        transfer.replay(*data)
    data[3]['first'] = data[2]['first'] = '20261224'
    with pytest.raises(ValueError, match='ISO'):
        transfer.replay(*data)


def test_training_only_bars_are_accepted_only_before_evaluation_and_never_replace_outcomes():
    data = list(panel())
    expected = transfer.replay(*data, resolution=True)

    def training(archive):
        return {**archive, 'origin': transfer.opening_archive.WARMUP, 'version': transfer.opening_update.VERSION,
                'windows': [{'day': w['day'], 'rows': w['rows']} for w in archive['windows']]}

    data[0] = training(data[0])
    assert transfer.replay(*data, resolution=True) == expected
    for index in range(1, len(data)):
        changed = data.copy()
        changed[index] = training(data[index])
        with pytest.raises(ValueError, match='same version'):
            transfer.replay(*changed, resolution=True)
    data[0]['version'] = 'other'
    with pytest.raises(ValueError, match='same version'):
        transfer.replay(*data, resolution=True)


def test_resolution_is_optional_reproducible_and_does_not_use_later_or_current_labels(tmp_path):
    data = panel()
    paths = []
    for i in [0, 1, 3, 4]:
        paths.append(tmp_path / f'{i}.json')
        paths[-1].write_text(json.dumps(data[i]))
    regular = cli.evaluate([paths], no_before=True)
    assert 'resolution' not in regular['periods'][1]['move']
    with pytest.raises(ValueError, match='matching archived'):
        cli.evaluate([paths], evidence=regular)
    report = cli.evaluate([paths], no_before=True, resolution=True, evidence=regular)
    assert report['noBefore'] and not report['eligible']
    assert report['combined']['move']['days'] == 3
    assert report['combined']['move']['resolution']['correct'] == sum(
        period['move']['resolution']['correct'] for period in report['periods'])
    scores = report['periods'][1]['move']
    assert 'additional' not in scores and scores['calibrationMissing'] == 0
    assert scores['resolutionVs']['probability']['gain'] == (
        scores['resolution']['correct'] - scores['probability']['correct'])
    before = report['groups'][0]['periods'][1]['days'][0]['rows']
    data[3]['windows'][0]['rows'][0]['move'] = .05
    data[4]['windows'][0]['rows'] = []
    after = transfer.replay(*data, resolution=True)['periods'][1]['days'][0]['rows']
    assert [r['resolution'] for r in before] == [r['resolution'] for r in after]


def test_paired_comparison_uses_whole_days_and_preserves_unsettled_slots():
    def group(code, correct):
        days = []
        for d, gain in enumerate(correct):
            row = {'code': code, 'blend': .6, 'bounded': .3 if gain else .6, 'probability': .48,
                   'ceiling': gain, 'move': None if d == 2 else -.01, 'priceMove': 0., 'shapeRank': 1,
                   'shapeTypicalRank': 1, 'shapeCohortRank': 1}
            days.append({'day': str(d), 'quotes': 1, 'rows': [row]})
        return {'codes': [code], 'periods': [{'first': '0', 'last': '2', 'days': days}]}

    groups = [group('A', [True, True, False]), group('B', [True, False, False])]
    result, = metrics.summarize(groups)
    gain = result['move']['boundedVs']['blend']
    assert gain == {'gain': 3, 'gainWithoutBest': 1, 'wins': 2, 'losses': 0, 'rateInterval95': [.5, 1.]}
    assert result['move']['ranks']['shapeRank'] == {'selected': 6, 'settled': 4, 'up': 0}
    assert result['priceMove']['samples'] == 6 and result['priceMove']['allUp'] == 0
    groups[1]['periods'][0]['last'] = '3'
    with pytest.raises(ValueError, match='Mismatched'):
        metrics.summarize(groups)
