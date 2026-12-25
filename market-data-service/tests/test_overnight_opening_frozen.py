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


def test_flat_counts_as_non_rise_and_rounded_probabilities_still_show_the_call():
    assert cli._probability({'primary': .5, 'up': False}, 'primary') == '50.00% · 命中'
    assert cli._probability({'primary': .5000001, 'up': False}, 'primary') == '>50.00% · 误报'
    assert cli._probability({'primary': .4999999}, 'primary') == '<50.00% · 未涨'
    assert cli._probability({'primary': None}, 'primary') == '无试验'
