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
    summary = cli.selection_markdown(report)
    assert '2026-12' in summary and '判涨数量贡献' in summary and '3 日' in summary
    assert '95% 区间' not in summary
    inconsistent = deepcopy(report)
    inconsistent['combined']['move']['samples'] -= 1
    with pytest.raises(ValueError, match='reconcile'):
        cli.selection_markdown(inconsistent)
    scores = report['periods'][1]['move']
    assert 'additional' not in scores and scores['calibrationMissing'] == 0
    assert scores['resolutionVs']['probability']['gain'] == (
        scores['resolution']['correct'] - scores['probability']['correct'])
    before = report['groups'][0]['periods'][1]['days'][0]['rows']
    data[3]['windows'][0]['rows'][0]['move'] = .05
    data[4]['windows'][0]['rows'] = []
    after = transfer.replay(*data, resolution=True)['periods'][1]['days'][0]['rows']
    assert [r['resolution'] for r in before] == [r['resolution'] for r in after]


def test_flat_history_preserves_prior_protocol_and_never_sees_the_exit_being_scored(tmp_path):
    data = panel()
    paths = []
    for i, item in enumerate(data):
        paths.append(tmp_path / f'{i}.json')
        paths[-1].write_text(json.dumps(item))
    prior = cli.evaluate([paths], resolution=True)
    assert 'flatHistory' not in prior['combined']['move']
    assert 'flatHistoryQuota' not in prior['combined']['move']
    report = cli.evaluate([paths], flat_history=True, evidence=prior)
    assert not report['eligible'] and report['flatHistoryVersion'] == transfer.opening_flat_history.VERSION
    assert report['combined']['move']['resolution'] == prior['combined']['move']['resolution']
    assert report == cli.evaluate([paths], flat_history=True, evidence=json.loads(json.dumps(report)))
    summary = cli.selection_markdown(report)
    assert '个股平盘修正' in summary and '误报' in summary and '少抓到' in summary
    assert '固定原判涨名额' in summary and '缺结算不递补' in summary
    scored = report['combined']['move']
    assert scored['flatHistoryQuota']['quotes'] == 24
    assert scored['flatHistoryQuota']['slots'] == report['combined']['priceMove']['flatHistoryQuota']['slots']
    assert scored['samples'] == 23 and scored['flatHistoryFallbacks'] == 0
    assert scored['flatHistoryVs']['resolution']['gain'] == (
        scored['flatHistory']['correct'] - scored['resolution']['correct'])
    before = report['groups'][0]['periods'][1]['days'][0]['rows']
    assert before[4]['flatHistoryFlats'] == before[4]['flatHistorySamples'] == 20
    assert before[4]['flatHistory'] < before[4]['resolution']
    assert before[0]['flatHistory'] == before[0]['resolution']
    data[3]['windows'][0]['rows'][4]['move'] = .05
    revised = transfer.replay(*data, flat_history=True)
    today = revised['periods'][1]['days'][0]['rows']
    assert [r['flatHistory'] for r in today] == [r['flatHistory'] for r in before]
    assert revised['periods'][2]['days'][0]['rows'][4]['flatHistoryFlats'] == 19
    assert revised['periods'][2]['days'][0]['rows'][1]['flatHistorySamples'] == 19


def test_activity_shift_pairs_every_prior_and_freezes_the_call_before_the_target(tmp_path):
    data = panel()
    batch = data[3]['windows'][0]['rows']
    batch[-1]['bar'].update(open=10.4, close=10.4, amount=1.e6)
    batch[3]['bar'].update(open=9.5, high=10.6, low=9., amount=3.e8)
    paths = []
    for i, item in enumerate(data):
        paths.append(tmp_path / f'{i}.json')
        paths[-1].write_text(json.dumps(item))
    old = cli.evaluate([paths], flat_history=True)
    assert 'activityShiftVersion' not in old
    assert 'activityShift' not in old['combined']['move']
    report = cli.evaluate([paths], activity_shift=True, evidence=old)
    assert not report['eligible']
    assert report['activityShiftVersion'] == transfer.opening_activity_shift.VERSION
    assert report == cli.evaluate([paths], activity_shift=True, evidence=json.loads(json.dumps(report)))
    text = cli.selection_markdown(report)
    assert '个股平盘修正与量价条件修正' in text and '判涨变化' in text and '缺结算不递补' in text
    for target in ('move', 'priceMove'):
        summary = report['combined'][target]
        assert summary['flatHistory'] == old['combined'][target]['flatHistory']
        assert summary['activityShiftQuota']['quotes'] == 24
        assert summary['samples'] == 23
        change = summary['activityShiftChanges']
        assert summary['activityShiftVs']['flatHistory']['gain'] == (
            change['recovered'] + change['avoided'] - change['falseAlarms'] - change['missed'])
    today = report['groups'][0]['periods'][1]['days'][0]['rows']
    assert today[3]['activityShift'] < today[3]['flatHistory']
    assert today[-1]['activityShift'] > today[-1]['flatHistory']
    assert today[1]['move'] is None and today[1]['activityShift'] == today[1]['flatHistory']
    data[3]['windows'][0]['rows'][1]['move'] = .12
    data[4]['windows'][0]['rows'] = []
    revised = transfer.replay(*data, activity_shift=True)['periods'][1]['days'][0]['rows']
    assert [r['activityShift'] for r in today] == [r['activityShift'] for r in revised]


def test_liquidity_order_preserves_base_quota_and_old_replay_before_exits(tmp_path):
    data = panel()
    paths = []
    for i, item in enumerate(data):
        paths.append(tmp_path / f'{i}.json')
        paths[-1].write_text(json.dumps(item))
    old = cli.evaluate([paths], activity_shift=True)
    assert 'liquidityOrderVersion' not in old
    report = cli.evaluate([paths], liquidity_order=True, evidence=old)
    assert report['liquidityOrderVersion'] == transfer.opening_liquidity.VERSION
    assert report == cli.evaluate([paths], liquidity_order=True, evidence=json.loads(json.dumps(report)))
    assert '基础版同名额试排' in cli.selection_markdown(report)
    for target in ('move', 'priceMove'):
        order = report['combined'][target]['liquidityOrder']
        base = old['combined'][target]['probability']
        assert order['quotes'] == 24 and order['samples'] == 23
        assert order['base']['correct'] == base['correct']
        assert order['slots'] == base['hits'] + base['falseAlarms'] + order['base']['missing']
        assert report['combined'][target]['activityShift'] == old['combined'][target]['activityShift']
    day = report['groups'][0]['periods'][1]['days'][0]['rows']
    assert sum(r['liquiditySelected'] for r in day) == sum(r['probability'] > .5 for r in day)
    assert any(r['activityShift'] != r['liquidityScore'] for r in day)
    data[3]['windows'][0]['rows'][1]['move'] = .15
    data[4]['windows'][0]['rows'] = []
    revised = transfer.replay(*data, liquidity_order=True)['periods'][1]['days'][0]['rows']
    for field in ('liquiditySelected', 'activityAtBaseQuota', 'liquidityScore'):
        assert [r[field] for r in day] == [r[field] for r in revised]
    assert 'activityQuotaVersion' not in report
    rotated = cli.evaluate([paths], evidence=report, activity_quota=True)
    assert rotated['activityQuotaVersion'] == transfer.opening_liquidity.ACTIVITY_VERSION
    assert '保留量价判涨名额' in cli.selection_markdown(rotated)
    assert rotated == cli.evaluate([paths], evidence=rotated, activity_quota=True)
    for target in ('move', 'priceMove'):
        totals = rotated['combined'][target]
        assert totals['liquidityOrder'] == report['combined'][target]['liquidityOrder']
        assert totals['activityQuota']['activity']['correct'] == totals['activityShift']['correct']
        assert totals['activityQuota']['samples'] == 23
    original = rotated['groups'][0]['periods'][1]['days'][0]['rows']
    revised = transfer.replay(*data, activity_quota=True)['periods'][1]['days'][0]['rows']
    assert [r['rotationSelected'] for r in original] == [r['rotationSelected'] for r in revised]
    assert 'supportedDirectionVersion' not in rotated
    test = cli.evaluate([paths], evidence=rotated, supported_direction=True)
    assert test == cli.evaluate([paths], evidence=test, supported_direction=True)
    assert test['supportedDirectionVersion'] == transfer.opening_supported.VERSION
    assert '放开名额后的方向核对' in cli.selection_markdown(test)
    for key in ('move', 'priceMove'):
        score = test['combined'][key]['supportedDirection']
        assert score['samples'] == 23 and score['quotes'] == 24
        assert score['base']['correct'] == rotated['combined'][key]['probability']['correct']
        assert score['rotation']['correct'] == rotated['combined'][key]['activityQuota']['trial']['correct']
    chosen = test['groups'][0]['periods'][1]['days'][0]['rows']
    revised = transfer.replay(*data, supported_direction=True)['periods'][1]['days'][0]['rows']
    for field in ('supportedRise', 'baseAtSupportedCount', 'activityAtSupportedCount'):
        assert [r[field] for r in chosen] == [r[field] for r in revised]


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


def test_stock_selection_effect_preserves_each_lists_breadth_and_daily_call_budget():
    def score(up, hits, alarms):
        return {'samples': 4, 'up': up, 'hits': hits, 'falseAlarms': alarms, 'correct': 4 - up + hits - alarms}

    # One broad rise, one broad fall. Perfect day calls do not distinguish stocks within either group.
    choices = [('01', score(4, 0, 0), score(4, 4, 0)), ('01', score(0, 0, 0), score(0, 0, 0))]
    assert metrics.selection_effect(choices) == {
        'days': 1, 'samples': 8, 'base': 4, 'trial': 8, 'gain': 4, 'callCountEffect': 4., 'stockEffect': 0.}
    # Replacing an incorrect pick with a true rise recovers both a hit and a false alarm.
    switch = ('02', score(1, 0, 1), score(1, 1, 0))
    effect = metrics.selection_effect([switch])
    assert effect['gain'] == effect['stockEffect'] == 2 and effect['callCountEffect'] == 0
    mixed = metrics.selection_effect([('03', score(1, 0, 0), score(1, 1, 0))])
    assert mixed['gain'] == 1 and mixed['stockEffect'] == 1.5 and mixed['callCountEffect'] == -.5
    assert metrics.selection_effect([]) is None
    with pytest.raises(ValueError, match='paired'):
        metrics.selection_effect([('04', score(1, 0, 0), score(2, 1, 1))])


def test_selection_intervals_keep_days_paired_and_reproducible_across_dates_and_lists():
    base = {'samples': 10, 'up': 5, 'hits': 0, 'falseAlarms': 0, 'correct': 5}
    trial = {**base, 'hits': 1, 'correct': 6}
    days = [(str(d), base, trial) for d in range(20)]
    assert 'gainBlockInterval95' not in metrics.selection_effect(days[:-1] * 2)
    positive = metrics.selection_effect(days)
    assert positive['gainBlockInterval95'] == positive['stockBlockInterval95'] == [.1, .1]
    opposite = days + [(d, b, a) for d, a, b in days]
    neutral = metrics.selection_effect(opposite)
    assert neutral == metrics.selection_effect(reversed(opposite))
    assert neutral['gainBlockInterval95'] == neutral['stockBlockInterval95'] == [0., 0.]
    assert cli.selection_markdown({'groups': []}).endswith('没有可配对的样本。\n')
