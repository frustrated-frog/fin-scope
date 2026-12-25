import importlib.util
from copy import deepcopy
import json
from pathlib import Path

import pytest

from finscope_market_data.overnight import opening_flat_history, opening_frozen, opening_resolution, opening_window
from test_overnight_opening_update import CODES, DAY, START, flow, mixed_opening, opening, outcome, price

spec = importlib.util.spec_from_file_location(
    'opening_frozen_cli', Path(__file__).parents[1] / 'scripts/evaluate_opening_frozen.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.fixture
def evidence(mixed_opening):
    auto, _, _ = mixed_opening
    with auto.service.store.connect() as db:
        db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.amount',
                   1000000. * CAST(substr(ended_at,9,2) AS INTEGER) + 1.e7)
                   WHERE substr(ended_at,12,5)='09:35'""")
    auto.tick()
    plan = auto.store.get(opening_window.plan_key(DAY))
    with auto.service.store.connect() as db:
        for group in plan['groups'].values():
            for r in group['rows'][:2]:
                outcome(db, r['reportId'], DAY + 'T10:01:00', .12)
        db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                   (CODES[-1], DAY + 'T09:35:00', price(DAY, '09:35', 15.).model_dump_json()))
        return opening_frozen.capture(db, START.replace(hour=11), 1)


def test_real_trial_cannot_be_overwritten_and_replays_offline_without_database(evidence, tmp_path):
    item, = evidence['evidence']
    assert 'refit' not in item
    item['refit'] = {'model': None}
    original = deepcopy(evidence)
    result = cli.evaluate(evidence)
    assert original == evidence and not result['eligible']
    group, = result['groups']
    assert group['mode'] == 'FROZEN_PAIR' and group['quotes'] == 6
    assert group['actual']['samples'] == group['paired']['trial']['samples'] == 2
    assert not group['verified']
    row = next(r for r in group['rows'] if r['code'] == CODES[-1])
    assert row['close'] == 11. and row['trial'] == item['quotes'][row['code']][opening_resolution.FIELD]
    archived = tmp_path / 'input.json'
    archived.write_text(json.dumps(result))
    saved = cli.run(None, tmp_path, archive=archived)
    assert json.loads(saved.read_text()) == result and not (tmp_path / 'summary.json').exists()
    text = saved.with_suffix('.md').read_text()
    assert '主预测与冻结试验' in text and '事后试算' not in text
    assert '判涨数量变化贡献' in text and '选股贡献' in text
    assert text.count('14:30、14:45') == 6 and '未计分 4 条' in text
    result['inputs']['report']['origin'] = 'REPLAY'
    archived.write_text(json.dumps(result))
    with pytest.raises(ValueError, match='modified'):
        cli.run(None, tmp_path, archive=archived)
    with pytest.raises(ValueError, match='forward settlement'):
        cli.evaluate(evidence)


def test_missing_frozen_trial_keeps_replay_separate_with_same_day_and_no_new_bar(evidence):
    item, = evidence['evidence']
    plan = item['plan']
    field = opening_resolution.FIELD
    item['refit'] = deepcopy(plan)
    original = {c: q[field] for c, q in item['quotes'].items()}
    plan['activityModel']['shape'].pop('resolution')
    item['plan'] = opening_window.seal({k: v for k, v in plan.items() if k != 'fingerprint'})
    for c, q in item['quotes'].items():
        payload = {k: v for k, v in q.items() if k not in ('fingerprint', field, opening_flat_history.FIELD)}
        item['quotes'][c] = opening_window.seal({**payload, 'planId': item['plan']['fingerprint']})
    result, = opening_frozen.compare(evidence)
    assert result['mode'] == 'REFIT_ON_FROZEN_BAR'
    extended = {**evidence, 'flatHistoryVersion': opening_flat_history.VERSION}
    replay, = opening_frozen.compare(extended)
    assert replay['mode'] == 'REFIT_ON_FROZEN_BAR'
    assert replay['paired']['flatHistory']['samples'] == 2
    assert all(r['flatHistory'] <= original[r['code']] for r in replay['rows'])
    malformed = deepcopy(extended)
    malformed['evidence'][0]['refit']['activityModel']['shape']['resolution']['statsId'] = 'modified'
    with pytest.raises(ValueError, match='Invalid replay calibration'):
        opening_frozen.compare(malformed)
    assert '试算不能计入前向成绩' in cli.markdown(cli.evaluate(evidence))
    assert not result['days'][0]['trainingChanged']
    item['refit']['model']['trainingId'] = 'changed'
    assert '与当时记录存在差异' in cli.markdown(cli.evaluate(evidence))
    assert {r['code']: r['trial'] for r in result['rows']} == original
    assert all(field not in q for q in item['quotes'].values())
    item['refit']['model']['through'] = DAY
    with pytest.raises(ValueError, match='cutoff'):
        opening_frozen.compare(evidence)
    item['refit']['model'] = None
    outcome_group, = opening_frozen.compare(evidence)
    assert not outcome_group['paired'] and outcome_group['actual']['samples'] == 2
    assert '选股贡献' not in cli.markdown(cli.evaluate(evidence))


def test_rejects_modified_seals_and_excludes_disagreeing_settlements(evidence):
    group = evidence['report']['groups'][0]
    row = group['windows'][0]['rows'][0]
    row['actualMove'] *= -1
    summary, = opening_frozen.compare(evidence)
    assert summary['quotes'] == 6 and summary['conflicts'] == 1 and summary['actual']['samples'] == 1
    row['close'] += .01
    with pytest.raises(ValueError, match='does not match'):
        opening_frozen.compare(evidence)
    item, = evidence['evidence']
    item['quotes'][CODES[0]]['probability'] = .9
    with pytest.raises(ValueError, match='Invalid opening quote'):
        opening_frozen.compare(evidence)
    item['plan']['day'] = '2026-12-22'
    with pytest.raises(ValueError, match='Invalid frozen plan'):
        opening_frozen.compare(evidence)


def test_flat_history_capture_uses_frozen_probabilities_and_reproduces_without_a_database(
        mixed_opening, evidence, tmp_path):
    auto, _, _ = mixed_opening
    with auto.service.store.connect() as db:
        inputs = opening_frozen.capture(db, START.replace(hour=11), 1, flat_history=True)
    item, = inputs['evidence']
    assert 'refit' not in item and 'historyOnly' not in item
    assert inputs['flatHistoryVersion'] == opening_flat_history.VERSION
    assert 'flatHistoryVersion' not in evidence
    item['historyOnly'] = {'references': {}}
    item['refit'] = {'model': None}
    result = cli.evaluate(inputs)
    group, = result['groups']
    assert group['mode'] == 'FROZEN_PAIR'
    assert all(r['flatHistory'] == item['quotes'][r['code']][opening_flat_history.FIELD] for r in group['rows'])
    assert group['flatHistoryQuota']['quotes'] == 6
    assert group['flatHistoryQuota']['slots'] == sum(r['trial'] > .5 for r in group['rows'])
    assert '缺结算不补位' in cli.markdown(result)
    without_quota = {k: v for k, v in inputs.items() if k != 'quotaVersion'}
    assert 'flatHistoryQuota' not in opening_frozen.compare(without_quota)[0]
    with pytest.raises(ValueError, match='quota version'):
        opening_frozen.compare({**inputs, 'quotaVersion': 'future'})
    with auto.service.store.connect() as db:
        early = opening_frozen.capture(db, START.replace(minute=39), 1, flat_history=True)
    assert 'flatHistoryQuota' not in opening_frozen.compare(early)[0]
    assert {s['samples'] for s in group['paired'].values()} == {2}
    assert '三种概率均取当天冻结值' in cli.markdown(result)
    archive = tmp_path / 'paired.json'
    archive.write_text(json.dumps(result))
    rerun = cli.run(None, tmp_path, archive=archive)
    assert json.loads(rerun.read_text()) == result
    assert '个股平盘修正相对量价校准' in rerun.with_suffix('.md').read_text()
    archive.write_text(json.dumps(cli.evaluate(evidence)))
    with pytest.raises(ValueError, match='Wrong version'):
        cli.run(None, tmp_path, archive=archive, flat_history=True)


def test_only_missing_history_is_rebuilt_when_resolution_was_already_sealed(mixed_opening, evidence, monkeypatch):
    auto, _, _ = mixed_opening
    item, = evidence['evidence']
    plan = item['plan']
    flags = plan['activityModel']['shape']['resolution'].pop('flatHistory')
    plan = opening_window.seal({k: v for k, v in plan.items() if k != 'fingerprint'})
    auto.store.put(opening_window.plan_key(DAY), plan)
    for code, quote in item['quotes'].items():
        prior = {k: v for k, v in quote.items() if k not in ('fingerprint', opening_flat_history.FIELD)}
        auto.store.put(opening_window.quote_key(DAY, code),
                       opening_window.seal({**prior, 'planId': plan['fingerprint']}))

    def forbid_refit(*args):
        pytest.fail('Refitted a previously sealed probability')

    monkeypatch.setattr(opening_window, 'prepare', forbid_refit)
    with auto.service.store.connect() as db:
        inputs = opening_frozen.capture(db, START.replace(hour=11), 1, flat_history=True)
    captured, = inputs['evidence']
    assert 'refit' not in captured and captured['historyOnly'] == flags
    summary, = opening_frozen.compare(inputs)
    assert summary['mode'] == 'HISTORY_ON_FROZEN_RESOLUTION'
    assert '修正结果不计前向成绩' in cli.markdown(cli.evaluate(inputs))
    for row in summary['rows']:
        sealed = item['quotes'][row['code']]
        assert row['trial'] == sealed[opening_resolution.FIELD]
        assert row['flatHistory'] == sealed[opening_flat_history.FIELD]
    captured['historyOnly']['sessions'][0] = DAY
    with pytest.raises(ValueError, match='Invalid stock flat history'):
        opening_frozen.compare(inputs)
    with pytest.raises(ValueError, match='version'):
        opening_frozen.compare({**inputs, 'flatHistoryVersion': 'future'})


def test_flat_counts_as_non_rise_and_rounded_probabilities_still_show_the_call():
    assert cli._probability({'primary': .5, 'up': False}, 'primary') == '50.00% · 命中'
    assert cli._probability({'primary': .5000001, 'up': False}, 'primary') == '>50.00% · 误报'
    assert cli._probability({'primary': .4999999}, 'primary') == '<50.00% · 未涨'
    assert cli._probability({'primary': None}, 'primary') == '无试验'
