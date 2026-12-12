from datetime import datetime, timedelta
import json
import sqlite3


from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.v2_evidence import DIRECTION, first_labels, observations, read_panel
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
    now[0] = now[0].replace(minute=30)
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
