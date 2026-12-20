from copy import deepcopy
from datetime import datetime
import json

import pytest

from finscope_market_data.overnight import tail_selection as model, tail_selection_review as review
from finscope_market_data.overnight.v2_evaluation import frozen, selection_board
from finscope_market_data.overnight.v2_ranking import study
from test_overnight_automation import flow
from test_overnight_v2 import panel

NOW = datetime(2026, 9, 10, 14, 30)
KEY = ('2026-09-10', '14:30')


def sample():
    data = panel()
    for group in data.values():
        for r in group:
            r['labels'][model.TARGET] = r['labels']['OPEN']
            r['forecasts'][model.TARGET] = r['forecasts']['OPEN']
    live = deepcopy(data['2026-09-09', '14:30'])
    for r in live:
        r.update(priorOnly=True, up=.43)
    return data, live


def test_midrank_and_tie_break_do_not_manufacture_stock_specific_information():
    values = [('b', 3, .1), ('c', 2, .3), ('d', 1, .2), ('a', 1, .2)]
    rows = [{'code': c, 'returnSignal': m, 'profitSignal': p} for c, m, p in values]
    ordered = model.ranked(rows)
    assert ordered == model.ranked(rows[::-1])
    assert [(r['code'], r['rank'], r['points']) for r in ordered] == [
        ('c', 1, 5), ('b', 2, 6), ('a', 3, 9.5), ('d', 3, 9.5)]
    ordered = model.ranked(rows[:3])
    assert ordered[0]['points'] == ordered[1]['points'] and ordered[0]['code'] == 'c'


def test_empirical_shift_weights_days_not_symbols_and_treats_zero_as_no_profit():
    groups = [[(None, 0., None)], [(None, -.02, None)] * 3]
    raw = {'returnSignal': -.01, 'rawExpected': .01, 'profitSignal': .4, 'rawLoss': .3}
    point, = model.adjusted([raw], groups)
    # Half the pooled mass is exactly zero. Mirroring the rest gives +/- 2% equal weights.
    assert point['profit'] == pytest.approx((.4 + .8 * .25) / 2)
    assert point['loss'] == pytest.approx((.3 + .8 * .25 + .2 * .5) / 2)
    assert point['expected'] == pytest.approx((.01 - .2 * .01) / 2)
    good, bad = model.adjusted([{**raw, 'returnSignal': .02}, {**raw, 'returnSignal': -.04}], groups)
    assert good['profit'] > bad['profit'] and good['loss'] < bad['loss']


def test_predict_ignores_live_outcomes_late_data_and_constant_close_priors():
    data, live = sample()
    result = study(data, NOW, live, 20)
    value = result['selection']
    assert value['days'] == 8 and value['through'] < NOW.isoformat()
    assert model.matches(result, live, KEY)
    assert all(r['priorOnly'] and 0 <= r['profit'] <= 1 - r['loss'] + 1e-10 for r in value['rows'])
    assert value['rows'][0]['code'] != '0'
    for r in live:
        r.pop('labels')
        r['up'] = .98
    for r in data['2026-09-09', '14:30']:
        r['labels']['10:00'] = NOW.isoformat(), 99.
    assert study(data, NOW, live[::-1], 20)['selection'] == value
    assert 'selection' not in study(data, NOW, live, 10)
    assert 'selection' not in study(data, NOW.replace(minute=45), live, 20)
    assert 'selection' not in study(data, NOW, live[:5], 20)
    flat = [{**r, 'features': live[0]['features']} for r in live]
    assert 'selection' not in study(data, NOW, flat, 20)
    holdings = {(day, '15:00'): group[:3] for (day, _), group in data.items()}
    assert 'selection' not in study(holdings, NOW.replace(hour=15, minute=0), live, 20)


def test_separate_version_full_cohort_cost_and_model_inputs_must_match():
    data, live = sample()
    result = study(data, NOW, live, 20)
    value = result['selection']
    assert json.dumps(value, allow_nan=False)
    assert not model.valid(value, KEY, 30)
    assert not model.valid(value, (KEY[0], '14:45'), 20)
    assert not model.matches(result, live[:-1], KEY)
    assert not model.matches({**result, 'asOf': '2026-09-11T14:30:00'}, live, KEY)
    for field in ('days', 'samples', 'through'):
        modified = {**value, field: '2026-08-30T10:10' if field == 'through' else value[field] + 1}
        modified['fingerprint'] = model.return_distribution.digest(
            {k: v for k, v in modified.items() if k != 'fingerprint'})
        assert not model.matches({**result, 'selection': modified}, live, KEY)
    for fields in [{'code': 'z'}, {'reportId': 'z'}, {'costBps': 30}, {'priorOnly': False}]:
        assert not model.matches(result, [{**live[0], **fields}, *live[1:]], KEY)
    bad = deepcopy(result)
    bad['targets']['10:00']['rows'][0]['expected'] = 1.
    assert not model.matches(bad, live, KEY)
    value['rows'][0]['profit'] = .02
    assert not model.valid(value, KEY, 20)


def test_selection_cannot_disable_other_studies(monkeypatch):
    data, live = sample()
    def unavailable(*args):
        raise ValueError()
    monkeypatch.setattr(model, 'predict', unavailable)
    result = study(data, NOW, live, 20)
    assert 'selection' not in result and result['selectionError'] == 'ValueError'
    assert result['distribution'] and result['targets']['10:00']['rows']


def test_late_selection_does_not_become_a_forward_observation(flow):
    auto, _, _, _ = flow
    data, live = sample()
    shadow = study(data, NOW, live, 20)
    shadow.update(origin='FORWARD', computedAt='2026-09-10T14:35:00')
    job = auto.store.claim('2026-09-10|TAIL|14:30', NOW, {'phase': 'PREDICT', 'signalDate': KEY[0],
            'cutoff': KEY[1], 'mode': 'TAIL_ENTRY'})
    auto.store.finish(job, NOW.replace(minute=35), status='COMPLETED', shadowStudy=shadow)
    with auto.service.store.connect() as db:
        assert 'selection' not in frozen(db, NOW.replace(hour=16))[KEY]


def orders():
    original = [{'code': str(i), 'expected': .1 - .01 * i} for i in range(7)]
    selected = [{'code': str(i), 'rank': rank} for rank, i in enumerate([7, 3, 1, 5, 2, 4, 6, 0], 1)]
    return original, selected


def test_shared_cohort_and_displayed_lists_are_frozen_before_joining_outcomes():
    original, selected = orders()
    pair = review.plan(original, selected, 3)
    displayed = review.plan(original, selected, 3, shared=False)
    assert list(pair['lists']['selected']) == ['3', '1', '5']
    assert list(displayed['lists']['selected']) == ['7', '3', '1']
    actual = {'0': .01, '1': .05, '2': -.02, '3': 0., '4': .3, '6': 0., '7': .1}
    review.settle(pair, actual)
    assert pair['missing'] == ['5'] and 'metrics' not in pair
    review.settle(displayed, actual)
    assert displayed['status'] == 'PAIRED'
    assert displayed['metrics']['original']['loss'] == pytest.approx(1 / 3)
    assert displayed['metrics']['selected']['profit'] == pytest.approx(2 / 3)
    assert review.plan(original[:5], selected, 3)['status'] == 'SHORT'


def test_boundary_ties_are_excluded_from_strict_pairs_and_split_in_sensitivity():
    original, selected = orders()
    selected[4]['rank'] = selected[3]['rank']
    pair = review.plan(original, selected, 3)
    assert pair['status'] == 'TIED'
    assert pair['lists']['selected'] == {'3': 1 / 3, '1': 1 / 3, '5': 1 / 6, '2': 1 / 6}
    review.settle(pair, {str(i): .1 if i == 5 else -.1 for i in range(7)})
    stats = review.paired_summary([{'pairs': {'3': pair}}], '3')
    assert stats['paired'] == 0 and stats['tied'] == 1
    assert stats['includingTies']['selected']['profit'] == pytest.approx(1 / 6)
    assert stats['includingTies']['net']['withoutBest'] is None


def test_day_balanced_metrics_and_remove_best_apply_to_daily_differences():
    rows = [{'control': {'profit': .5, 'loss': .25, 'expected': 0.},
             'profitSignal': .5, 'profit': .75, 'rawLoss': .1, 'loss': 0., 'rawExpected': 0.,
             'expected': .01, 'actual': .01}]
    days = [{'records': rows * 10}, {'records': [{**rows[0], 'actual': -.02}, {**rows[0], 'actual': None}]}]
    stats = review.scores(days)
    assert (stats['days'], stats['samples'], stats['predictions']) == (2, 11, 12)
    assert stats['actual'] == stats['actualLoss'] == .5
    assert stats['control']['profitBrier'] == stats['distribution']['profitBrier'] == .25
    assert stats['selected']['profitBrier'] == .3125 and stats['selected']['mae'] == .015
    original, selected = orders()
    pairs = []
    for outcome in [.12, -.03, 0.]:
        pair = review.plan(original, selected, 3)
        review.settle(pair, {str(i): outcome if i == 3 else 0. for i in range(7)})
        pairs.append(pair)
    summary = review.compare(pairs)
    assert summary['net']['withoutBest'] == pytest.approx(-.005)
    assert summary['profit']['wins'] == 1 and summary['profit']['ties'] == 2


def test_forward_never_in_replay_segments_and_simulation_includes_unsettled_dates(monkeypatch):
    assert review.segment('2026-12-13', True) == 'DEVELOPMENT'
    assert review.segment('2026-12-14', True) == review.segment('2026-12-18', True) == 'HOLDOUT'
    assert review.segment('2026-12-21', True) == 'LATER_REPLAY'
    assert review.segment('2026-12-14', False) == 'FORWARD'
    schedules = []
    def simulate(db, schedule, cutoff, capital, through):
        schedules.append(schedule)
        return {'capital': capital}
    monkeypatch.setattr(review, 'simulate', simulate)
    pair = review.plan(*orders(), 3)
    review.settle(pair, {'1': .01})
    windows = [{'day': '2026-12-14', 'pairs': {'3': pair}}]
    books = review.account_checks(None, windows, '14:45', NOW)
    assert len(books) == 4 and all(schedule.get('2026-12-14') for schedule in schedules)


def test_reference_picks_same_family_as_horizon_view_and_preserves_empty_extra(flow):
    auto, _, _, _ = flow
    base = [str(i) for i in range(6)]
    expanded = base[:4] + ['6', '7']
    job = auto.store.claim('2026-09-10|TAIL|14:30', NOW, {'phase': 'PREDICT', 'signalDate': KEY[0],
            'cutoff': KEY[1], 'mode': 'TAIL_ENTRY'})
    results = [{'instrumentCode': str(i), 'evidenceKind': 'FORWARD', 'reportId': str(i),
                'projections': {'10:00': {'JOINT': -.01 * i, **({'DAILY_MINUTE': .01 * i} if i < 6 else {})}}}
               for i in range(8)]
    auto.store.finish(job, NOW.replace(minute=32), status='COMPLETED', results=results[:6],
                      extraResults=results[6:], sourceCohorts={'base': base, 'expanded': expanded})
    with auto.service.store.connect() as db:
        family, order = review.reference(db, KEY)
        assert family == 'JOINT' and [r['code'] for r in order] == base


def test_only_matching_replays_are_visible_and_live_always_has_precedence(flow):
    from finscope_market_data.overnight.direction_dataset import TARGET

    auto, _, _, _ = flow
    store = auto.service.store
    data, live = sample()
    shadow = study(data, NOW, live, 20)
    shadow.update(origin='FORWARD', computedAt='2026-09-10T14:31:00')
    results = [{'instrumentCode': r['code'], 'reportId': r['reportId'], 'evidenceKind': 'FORWARD',
                'costBps': 20, 'direction': {'target': TARGET, 'upProbability': .43, 'selectedModel': 'PRIOR'}}
               for r in live]
    job = {'key': '2026-09-10|TAIL|14:30', 'signalDate': KEY[0], 'cutoff': KEY[1], 'phase': 'PREDICT',
           'mode': 'TAIL_ENTRY', 'results': results, 'shadowStudy': shadow,
           'snapshotAt': '2026-09-10T14:22:00', 'finishedAt': '2026-09-10T14:32:00'}
    now = NOW.replace(hour=16)
    assert selection_board(store, job, now)['origin'] == 'FORWARD'
    reference = {'code': live[0]['code'], 'reportId': live[0]['reportId'], 'expected': .01}
    job['sourceStudy'] = {'targets': {'10:00': {'family': 'JOINT', 'base': [reference]}}}
    with pytest.raises(ValueError, match='Unverified original'):
        selection_board(store, job, now)
    results[0]['projections'] = {'10:00': {'JOINT': .01}}
    assert selection_board(store, job, now)['origin'] == 'FORWARD'
    value = shadow.pop('selection')
    assert selection_board(store, job, now) is None
    folder = store.path.parent / 'overnight-v2'
    folder.mkdir()
    replay = {'origin': 'REPLAY', 'through': '2026-09-10T15:45:00', 'version': shadow['version'],
              'selection': {'version': model.VERSION, 'latest': {'14:30': value}}}
    (folder / 'summary.json').write_text(json.dumps(replay))
    assert selection_board(store, job, now)['origin'] == 'REPLAY'
    assert 'selection' not in shadow and 'selectionBoard' not in job
    assert selection_board(store, job, now.replace(hour=15, minute=0)) is None
    assert selection_board(store, {**job, 'key': job['key'] + '|RECOVERY|'}, now) is None
    with pytest.raises(ValueError, match='Unverified original'):
        selection_board(store, {**job, 'results': results[1:]}, now)
    assert selection_board(store, {**job, 'results': results[:-1]}, now) is None
    shadow['selection'] = value
    assert selection_board(store, job, now)['origin'] == 'FORWARD'
    shadow['computedAt'] = '2026-09-10T14:35:00'
    assert selection_board(store, job, now) is None


def test_paired_day_stock_contributions_reconcile_and_pending_ones_stay_unattributed():
    original, selected = orders()
    pair = review.plan(original, selected, 3)
    outcomes = {str(i): (i - 3) / 100 for i in range(8)}
    window = {'day': KEY[0], 'family': 'JOINT', 'shared': 7, 'size': 8, 'pairs': {'3': pair},
              'names': {'1': '共同样本'}, 'records': [{'code': k, 'actual': v} for k, v in outcomes.items()]}
    assert all(r['difference'] is None for r in review.detail(window)['picks'])
    review.settle(pair, outcomes)
    picks = review.detail(window)['picks']
    assert len(picks) == 5
    assert next(r['difference'] for r in picks if r['name'] == '共同样本') == 0
    assert sum(r['difference'] for r in picks) == pytest.approx(
        pair['metrics']['selected']['net'] - pair['metrics']['original']['net'])


def test_missing_execution_missing_observation_and_not_due_use_the_report_clock():
    import sqlite3

    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_outcome(prediction_id,observed_at,payload)')
    row = {'reportId': 'one'}
    day = '2026-12-18'
    target = datetime(2026, 12, 21, 10, 0)
    after = target.replace(minute=1)
    assert review.missing_reason(db, row, day, target) == 'NOT_DUE'
    assert review.missing_reason(db, row, day, after) == 'NOT_OBSERVED'
    db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)',
               ('one', after.isoformat(), json.dumps({'missingReasons': ['10:00:EXIT_UNVERIFIED']})))
    assert review.missing_reason(db, row, day, after) == 'NOT_OBSERVED'
    later = after.replace(minute=5)
    assert review.missing_reason(db, row, day, later) == 'EXIT_UNVERIFIED'
    assert review.missing_reason(db, {**row, 'actionKnownAt': after.isoformat()}, day, later) == 'EX_DATE'
    for i, (reason, expected) in enumerate([('ENTRY_NOT_EXECUTABLE', 'ENTRY_NOT_EXECUTABLE'),
                                            ('ENTRY_DATA_MISSING', 'ENTRY_DATA_MISSING'),
                                            ('10:00:DATA_MISSING_OR_NOT_DUE', 'EXIT_DATA_MISSING')]):
        db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)',
                   (str(i), after.isoformat(), json.dumps({'missingReasons': [reason]})))
        assert review.missing_reason(db, {'reportId': str(i)}, day, later) == expected
    db.close()


def test_unverified_reference_does_not_remove_original_leaders_or_skip_probability_checks(monkeypatch, flow):
    data, live = sample()
    snapshot = study(data, NOW, live, 20)
    original = [{'code': r['code'], 'reportId': r['reportId'], 'expected': .1 - i * .01}
                for i, r in enumerate(live)]
    for r, expected in zip(live, original, strict=True):
        r['forecasts'][model.TARGET] = {'JOINT': expected['expected']}
    assert review.reference_matches('JOINT', original, live)
    assert not review.reference_matches('JOINT', original[::-1], live)
    assert not review.reference_matches('JOINT', [original[0], *original], live)
    assert not review.reference_matches('LOCAL', original, live)
    assert not review.reference_matches('JOINT', original, live[1:])
    for change in [{'reportId': 'wrong'}, {'expected': .2}, {'expected': float('nan')}, {'expected': True}]:
        assert not review.reference_matches('JOINT', [{**original[0], **change}, *original[1:]], live)

    original[0]['reportId'] = 'other'
    monkeypatch.setattr(review, 'reference', lambda *_: ('JOINT', original))
    entry = {'day': KEY[0], 'cutoff': KEY[1], 'study': snapshot}
    with flow[0].service.store.connect() as db:
        review.attach(db, entry, live, NOW.replace(hour=16))
    summary, accounts = review.summarize(None, [entry], NOW.replace(hour=16), False)
    group = summary['groups'][0]
    assert group['top']['unverified'] == group['displayed']['unverified'] == 1
    assert group['top']['short'] == group['top']['pending'] == group['top']['paired'] == 0
    assert group['scores']['samples'] == len(live) and group['history'][0]['status'] == 'UNVERIFIED'
    assert not accounts and not group['benchmark']['dates']


def test_ex_date_checks_preserve_price_metrics_and_require_both_complete_top_threes(monkeypatch, flow):
    data, live = sample()
    snapshot = study(data, NOW, live, 20)
    original = [{'code': r['code'], 'reportId': r['reportId'], 'expected': r['forecasts'][model.TARGET]['JOINT']}
                for r in live]
    monkeypatch.setattr(review, 'reference', lambda *_: ('JOINT', original))
    entry = {'day': KEY[0], 'cutoff': KEY[1], 'study': snapshot}
    through = datetime(2026, 9, 11, 16)
    for row in live:
        row['actionCoverageAt'] = '2026-09-11T15:30:00'
    del live[4]['actionCoverageAt']
    with flow[0].service.store.connect() as db:
        review.attach(db, entry, live, through)
    baseline = entry['selectionReview']
    result = review.action_review([baseline])
    assert result['dates'] == [KEY[0]] and result['scores']['samples'] == len(live) - 1
    assert result['top'] == review.compare([baseline['pairs']['3']])
    assert review.detail(baseline)['uncheckedActions'] == ['4']

    for leader in (0, 9):
        live[leader]['actionCoverageAt'] = through.isoformat()
        with flow[0].service.store.connect() as db:
            review.attach(db, entry, live, through)
        current = entry['selectionReview']
        assert current['pairs'] == baseline['pairs']
        assert review.scores([current]) == review.scores([baseline])
        checked = review.action_review([current])
        assert not checked['dates'] and checked['top'] == {'paired': 0}
        assert checked['scores']['samples'] == len(live) - 2
        assert checked['scores']['selected']['profitBrier'] == pytest.approx(sum(
            (r['profit'] - (r['actual'] > 0)) ** 2 for r in current['records']
            if r['code'] not in {'4', str(leader)}) / (len(live) - 2))
        live[leader]['actionCoverageAt'] = '2026-09-11T15:30:00'


def test_latest_settlement_is_clock_bounded_and_never_replaces_a_missing_pick(flow):
    original, selected = orders()
    outcomes = {str(i): .01 for i in range(8)}
    first_at = '2026-12-18T10:01:00'
    latest_at = '2026-12-18T10:16:00'
    live = [{'code': code, 'reportId': f'r{code}', 'labels': {model.TARGET: (first_at, net)}}
            for code, net in outcomes.items()]
    pair = review.plan(original, selected, 3)
    review.settle(pair, outcomes)
    window = {'pairs': {'3': pair}, 'records': [{'code': k, 'actual': v} for k, v in outcomes.items()]}
    with flow[0].service.store.connect() as db:
        def insert(code, stamp, *returns):
            items = [{'target': model.TARGET, 'actualNetReturn': net} for net in returns]
            db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)',
                       ('r' + code, stamp, json.dumps({'targets': [*items, {'target': 'CLOSE', 'actualNetReturn': .5}]})))
        insert('1', first_at, .01)
        insert('1', '2026-12-18T10:05:00', .04)
        insert('1', latest_at, .01)
        insert('3', latest_at, -.02)
        insert('4', latest_at, 0)
        insert('2', '2026-12-18T10:17:00')
        assert review.settlement_changes(db, live, outcomes, datetime.fromisoformat(first_at)) == {}
        at_revision = review.settlement_changes(db, live, outcomes, datetime.fromisoformat(latest_at))
        assert set(at_revision) == {'1'} and at_revision['1']['latest'] == .04
        changes = review.settlement_changes(db, live, outcomes, datetime(2026, 12, 18, 10, 17))
        assert set(changes) == {'3', '4'} and changes['3']['latestAt'] == latest_at
        summary = review.revision_review([{**window, 'revisions': changes}])
        assert summary['changed'] == summary['profitFlips'] == 2
        assert summary['changedPicks'] == summary['lossFlips'] == 1
        assert summary['maxChange'] == pytest.approx(.03)
        assert summary['first'] == review.compare([pair])
        assert summary['latest']['original'] == summary['first']['original']
        assert summary['latest']['selected']['profit'] == pytest.approx(2 / 3)
        assert summary['latest']['selected']['net'] == pytest.approx(0)
        changes = review.settlement_changes(db, live, outcomes, datetime(2026, 12, 18, 10, 18))
        missing = review.revision_review([{**window, 'revisions': changes}])
        assert missing['unavailable'] == 1
        assert missing['first'] == missing['latest'] == {'paired': 0}
        assert pair['metrics']['selected']['profit'] == 1
        insert('2', '2026-12-18T10:19:00', .01, .03)
        insert('3', '2026-12-18T10:19:00', True)
        db.execute("INSERT INTO overnight_outcome VALUES ('r1','2026-12-18T10:19:00','invalid')")
        invalid = review.settlement_changes(db, live, outcomes, datetime(2026, 12, 18, 10, 20))
        assert all(invalid[code]['latest'] is None for code in ['1', '2', '3'])
