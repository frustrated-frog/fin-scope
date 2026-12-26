from datetime import datetime, timedelta
import json
import sqlite3


from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.v2_evidence import DIRECTION, exit_action, first_labels, observations, read_panel
from finscope_market_data.overnight.v2_execution import rights
from finscope_market_data.overnight.v2_ranking import study, training_groups, MIN_DAYS
from test_overnight_automation import flow


def panel():
    data = {}
    for i in range(MIN_DAYS + 1):
        day = f'2026-09-{i + 1:02}'
        stamp = f'2026-09-{i + 2:02}T15:01:00'
        data[day, '14:30'] = [
            {'code': str(j), 'reportId': f'{day}-{j}', 'features': [j, i, None], 'up': .3 + j / 25,
             'availableAt': day + 'T14:32', 'costBps': 20,
             'forecasts': {'OPEN': {'LOCAL': j / 100, 'JOINT': -j / 100}},
             'labels': {'OPEN': (stamp, (j - 5) / 100), 'CLOSE': (stamp, (5 - j) / 100),
                        DIRECTION: (stamp, int(j > 4))}}
            for j in range(10)]
    return data


def test_walk_forward_keeps_times_costs_and_future_revisions_out_of_training():
    data = panel()
    now = datetime(2026, 9, 10, 14, 30)
    last = data['2026-09-09', '14:30']
    live = [{k: v for k, v in r.items() if k != 'labels'} for r in last]
    first = study(data, now, live, 20)
    assert first['direction']['days'] == MIN_DAYS
    assert all(0 < r['calibrated'] < 1 for r in first['direction']['rows'])
    ranking = first['targets']['OPEN']
    assert len(ranking['rows']) == 10 and ranking['through'] < now.isoformat()
    assert ranking['preferred'] == 'LOCAL'
    assert ranking['rows'][0]['score'] > ranking['rows'][-1]['score']
    assert 'rows' not in first['targets']['10:00']
    assert not training_groups(data, now, 'OPEN', 30)
    assert not training_groups(data, now.replace(minute=45), 'OPEN', 20)
    last[0]['labels']['OPEN'] = (now.isoformat(), 999)
    assert study(data, now, live, 20) == first
    assert json.dumps(first, allow_nan=False)


def test_ex_date_exclusion_only_after_observation_and_no_retroactive_group():
    data = panel()
    group = data['2026-09-01', '14:30']
    now = datetime(2026, 9, 10, 14, 30)
    group[0]['actionKnownAt'] = now.isoformat()
    group[1]['availableAt'] = now.isoformat()
    assert len(training_groups(data, now, 'OPEN', 20)[0]) == 9
    group[0]['actionKnownAt'] = (now - timedelta(seconds=1)).isoformat()
    assert len(training_groups(data, now, 'OPEN', 20)[0]) == 8


def test_observations_require_forward_matching_direction_and_deduplicate():
    row = {'instrumentCode': '600001.SH', 'reportId': 'a', 'evidenceKind': 'FORWARD',
           'direction': {'target': TARGET, 'upProbability': .6}}
    entries = [{**row, 'direction': {'target': 'OLD', 'upProbability': .8}},
               {**row, 'evidenceKind': 'RETROSPECTIVE'}, row, row]
    assert len(observations([], entries, '14:30')) == 1


def test_labels_require_mature_exit_and_first_available_snapshot():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_outcome(prediction_id,observed_at,payload)')
    for stamp, value in [('09:30', .98), ('09:35', .03), ('15:01', .02)]:
        payload = {'targets': [{'target': 'OPEN', 'actualNetReturn': value}],
                   'closeDirection': {'status': 'SETTLED', 'actualUp': True}}
        db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)', ('a', '2026-09-10T' + stamp, json.dumps(payload)))
    report = {'id': 'a', 'targetDate': '2026-09-10'}
    assert first_labels(db, report, datetime(2026, 9, 10, 14, 30)) == {'OPEN': ('2026-09-10T09:35', .03)}
    assert first_labels(db, report, datetime(2026, 9, 11))[DIRECTION][1] == 1
    db.close()


def test_shadow_freezes_without_overwriting_incumbent_and_fails_independently(flow, monkeypatch):
    from finscope_market_data.overnight import automation
    auto, now, _, _ = flow
    auto.service.generate = lambda *args, **kwargs: {'id': 'a', 'status': 'WATCH', 'evidenceKind': 'FORWARD',
        'warnings': [], 'closeDirection': {'target': TARGET, 'upProbability': .61}}
    auto.tick()
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    first = auto.store.job('2026-09-21|TAIL|14:30')
    assert first['shadowStudy']['direction']['days'] == 0
    assert first['shadowStudy']['origin'] == 'FORWARD'
    assert first['results'][0]['direction']['upProbability'] == .61
    def fail(*args):
        raise ValueError('bad historical evidence')
    monkeypatch.setattr(automation, 'forward_study', fail)
    for minute in (40, 45):
        now[0] = now[0].replace(minute=minute)
        auto.tick()
    second = auto.store.job('2026-09-21|TAIL|14:45')
    assert second['shadowError'] == 'ValueError' and second['predictionCount'] == 1
    with auto.service.store.connect() as db:
        assert not read_panel(db, now[0] + timedelta(days=1))


def test_pair_does_not_replace_a_missing_top_pick_with_a_known_winner():
    from finscope_market_data.overnight.v2_evaluation import pair
    rows = panel()['2026-09-01', '14:30']
    rows[0]['labels'] = {}
    ranked = [{'code': r['code'], 'reportId': r['reportId']} for r in rows]
    comparison = pair(rows, ranked, 'OPEN', 3)
    assert comparison['selected'] == ['0', '1', '2']
    assert comparison['missing'] == ['0'] and 'shadow' not in comparison
    assert not pair(rows, ranked[:2], 'OPEN', 3)


def test_book_preserves_unsold_position_and_retries_on_next_session(flow):
    from finscope_market_data.overnight.v2_execution import simulate
    from finscope_market_data.overnight.models import MinuteBar
    auto, _, _, _ = flow
    code = '600001.SH'
    def bar(day, stamp, volume=20000):
        return MinuteBar(ended_at=datetime.fromisoformat(f'2026-09-{day}T{stamp}'), open=10, low=9.9,
                         high=10.1, close=10, volume=volume, amount=10 * volume)
    auto.service.store.save_bars(code, [bar(21, '14:40'), bar(21, '15:00'), bar(22, '10:05', 100),
                                       bar(22, '15:00'), bar(23, '10:05')])
    with auto.service.store.connect() as db:
        result = simulate(db, {'2026-09-21': [code], '2026-09-22': [code]}, '14:30', 10000,
                          datetime(2026, 9, 23, 16))
    assert result['events'][0]['quantity'] == 300
    assert result['fills'] == 2 and result['remaining'] == 0
    assert result['fees'] > 10 and result['return'] < 0
    assert result['events'][2]['reason'] == '余仓占用'
    assert [p['holdings'] for p in result['curve']] == [1, 1, 0]


def test_dashboard_separates_late_runs_and_versioned_replay(flow):
    from finscope_market_data.overnight.v2_evaluation import dashboard, frozen
    from finscope_market_data.overnight.v2_ranking import VERSION
    auto, now, _, _ = flow
    folder = auto.service.store.path.parent / 'overnight-v2'
    folder.mkdir()
    path = folder / 'summary.json'
    path.write_text(json.dumps({'origin': 'REPLAY', 'version': 'OLD'}))
    assert 'replay' not in dashboard(auto.service.store, now[0])
    path.write_text(json.dumps({'origin': 'REPLAY', 'version': VERSION}))
    job = auto.store.claim('2026-09-21|TAIL|14:30', now[0], {'phase': 'PREDICT'})
    auto.store.finish(job, now[0], status='COMPLETED', shadowStudy={'origin': 'LATE', 'version': VERSION})
    with auto.service.store.connect() as db:
        assert not frozen(db, now[0] + timedelta(hours=1))
    summary = dashboard(auto.service.store, now[0] + timedelta(hours=1))
    assert summary['forward']['groups'] == [] and summary['replay']['origin'] == 'REPLAY'


def test_exit_action_agrees_with_books_at_the_audit_clock_and_keeps_the_first_ex_date():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_action_verification(code,received_at,payload)')
    day, code = '2026-12-17', '600000.SH'
    now = datetime(2026, 12, 18, 9)

    def store(stamp, **fields):
        record = {'instrumentCode': code, 'fromDate': '2026-10-01', 'throughDate': day,
                  'receivedAt': stamp.isoformat(), 'status': 'COVERED', 'source': 'BAOSTOCK_ADJUST_FACTOR',
                  'exDates': [], **fields}
        db.execute('INSERT INTO overnight_action_verification VALUES (?,?,?)', (code, stamp.isoformat(), json.dumps(record)))

    def check(stamp, status, received=None):
        assert exit_action(db, code, day, stamp) == (status, received.isoformat() if received else None)
        assert rights(db, code, day, stamp) == status

    db.execute("INSERT INTO overnight_action_verification VALUES (?,?,'broken')", (code, day + 'T20:00:00'))
    store(datetime(2026, 12, 17, 21))
    invalid = [{'source': 'UNKNOWN'}, {'instrumentCode': '600001.SH'}, {'status': 'FAILED'}, {'receivedAt': day},
               {'throughDate': '2026-12-16'}, {'fromDate': '2026-11-31'}, {'exDates': ['2026-12-18']},
               {'exDates': day}, {'dividends': [{'ex_date': day}]}]
    for i, fields in enumerate(invalid):
        store(now.replace(minute=i), **fields)
    clean = now.replace(minute=15)
    ex = now.replace(minute=20)
    store(clean)
    store(ex, exDates=[day])
    store(now.replace(minute=25))
    check(clean, 'UNKNOWN')
    check(ex, 'VERIFIED', clean)
    check(ex + timedelta(seconds=1), 'EX_DATE', ex)
    check(now.replace(minute=30), 'EX_DATE', ex)
    db.close()


def test_forward_panel_skips_unfrozen_jobs_before_reading_outcomes(monkeypatch):
    from finscope_market_data.overnight import v2_evidence, v2_evaluation

    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key,payload)')
    days = ['2026-12-14', '2026-12-15']
    for day in days:
        for slot in ['14:30', '14:45', '15:00']:
            job = {'signalDate': day, 'cutoff': slot, 'phase': 'PREDICT', 'startedAt': f'{day}T{slot}'}
            mode = 'HOLDING' if slot == '15:00' else 'TAIL'
            db.execute('INSERT INTO overnight_automation_job VALUES(?,?)', (f'{day}|{mode}|{slot}', json.dumps(job)))
    calls = []

    def record_window(db, job, through):
        calls.append((job['signalDate'], job['cutoff']))
        return []

    monkeypatch.setattr(v2_evidence, 'archived_window', record_window)
    frozen = {(days[0], '14:30'): {}, (days[1], '15:00'): {}}
    monkeypatch.setattr(v2_evaluation, 'frozen', lambda *_: frozen)
    through = datetime(2026, 12, 16, 10)
    v2_evaluation.evaluate(db, through)
    assert calls == list(frozen)
    calls.clear()
    v2_evaluation.evaluate(db, through, replay=True)
    assert len(calls) == 6
    calls.clear()
    read_panel(db, through, '14:30')
    assert calls == [(day, '14:30') for day in days]
    db.close()


def test_holdings_use_last_five_due_sessions_and_separate_missing_or_baseline_calls():
    from finscope_market_data.overnight.v2_evaluation import due_holdings, recent_holdings

    through = datetime(2026, 12, 21, 18, 30)
    dates = list(due_holdings(through))
    assert dates[0] == ('2026-12-18', '15:00') and dates[-1] == ('2026-12-14', '15:00')
    assert list(due_holdings(through.replace(hour=14)))[0] == dates[1]
    assert list(due_holdings(datetime(2026, 12, 22, 9))) == dates
    row = {'up': .44, 'labels': {DIRECTION: ('2026-12-21T15:30:00', 1)}}
    panel = {dates[0]: [row, {**row, 'priorOnly': True}, {**row, 'actionKnownAt': '2026-12-21T18:00:00'},
                       {**row, 'labels': {DIRECTION: (through.isoformat(), 0)}}],
             dates[1]: [{**row, 'labels': {}}],
             ('2026-12-11', '15:00'): [row], ('2026-12-18', '14:30'): [row]}
    first, second = recent_holdings(panel, through)
    assert first == {'day': '2026-12-18', 'target': '2026-12-21', 'observations': [{'actualUp': True, 'probability': .44}],
                     'exDate': 1, 'baseline': 1, 'pending': 1, 'unchecked': 1}
    assert second['pending'] == 1 and not second['observations']
