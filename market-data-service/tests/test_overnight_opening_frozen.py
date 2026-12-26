import importlib.util
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path

import pytest

from finscope_market_data.overnight import opening_flat_history, opening_frozen, opening_frozen_prices, opening_marks
from finscope_market_data.overnight import opening_activity_shift, opening_direction, opening_resolution, opening_window
from finscope_market_data.overnight import opening_liquidity
from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.provider import MinuteBatch
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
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
    assert 'priceCheck' not in group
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
    excluded = ('fingerprint', field, opening_flat_history.FIELD, opening_activity_shift.FIELD, opening_liquidity.SCORE)
    for c, q in item['quotes'].items():
        payload = {k: v for k, v in q.items() if k not in excluded}
        item['quotes'][c] = opening_window.seal({**payload, 'planId': item['plan']['fingerprint']})
    result, = opening_frozen.compare(evidence)
    assert result['mode'] == 'REFIT_ON_FROZEN_BAR'
    extended = {**evidence, 'flatHistoryVersion': opening_flat_history.VERSION}
    replay, = opening_frozen.compare(extended)
    assert replay['mode'] == 'REFIT_ON_FROZEN_BAR'
    assert replay['paired']['flatHistory']['samples'] == 2
    shifted = cli.evaluate({**extended, 'activityShiftVersion': opening_activity_shift.VERSION})
    assert shifted['groups'][0]['mode'] == 'REFIT_ON_FROZEN_BAR'
    assert shifted['groups'][0]['paired']['activityShift']['samples'] == 2
    assert '主预测与三项事后试算' in cli.markdown(shifted)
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
    assert group['priceCheck']['missing'] == 6 and not group['priceCheck']['scores']
    assert '暂无三种概率齐全' in cli.markdown(result)
    legacy = {k: v for k, v in inputs.items() if k != 'priceComparisonVersion'}
    assert 'priceCheck' not in opening_frozen.compare(legacy)[0]
    assert group['flatHistoryQuota']['slots'] == sum(r['trial'] > .5 for r in group['rows'])
    assert '缺结算不补位' in cli.markdown(result)
    without_quota = {k: v for k, v in inputs.items() if k != 'quotaVersion'}
    assert 'flatHistoryQuota' not in opening_frozen.compare(without_quota)[0]
    with pytest.raises(ValueError, match='quota version'):
        opening_frozen.compare({**inputs, 'quotaVersion': 'future'})
    with auto.service.store.connect() as db:
        early = opening_frozen.capture(db, START.replace(minute=39), 1, flat_history=True)
    assert 'flatHistoryQuota' not in opening_frozen.compare(early)[0]
    assert 'priceComparisonVersion' not in early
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
    plan['activityModel']['shape']['resolution'].pop('activityShiftVersion')
    plan['activityModel']['shape']['resolution'].pop('activityQuotaVersion')
    plan = opening_window.seal({k: v for k, v in plan.items() if k != 'fingerprint'})
    auto.store.put(opening_window.plan_key(DAY), plan)
    for code, quote in item['quotes'].items():
        prior = {k: v for k, v in quote.items()
                 if k not in ('fingerprint', opening_flat_history.FIELD, opening_activity_shift.FIELD,
                              opening_liquidity.SCORE)}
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
    shifted = cli.evaluate({**inputs, 'activityShiftVersion': opening_activity_shift.VERSION})
    assert shifted['groups'][0]['mode'] == 'HISTORY_ON_FROZEN_RESOLUTION'
    assert '主预测、冻结量价与两项事后试算' in cli.markdown(shifted)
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


@pytest.fixture
def marked(mixed_opening, evidence):
    auto, now, _ = mixed_opening
    start, _ = opening_marks.bounds(DAY)
    now[0] = start
    flat = price(DAY, '10:00').model_copy(update={'open': 11., 'high': 11., 'low': 11.})
    auto.opening.freeze_marks(start, {
        CODES[-1]: MinuteBatch([flat], 'SINA_5M_RAW', []),
        CODES[2]: MinuteBatch([price(DAY, '10:00', 11.5)], 'EASTMONEY_5M_RAW', []),
        CODES[3]: MinuteBatch([price(DAY, '10:00', 11.1)], 'SINA_5M_RAW', [])})
    auto.store.put(opening_marks.key(DAY, CODES[4]), {'frozenAt': start.isoformat()})
    with auto.service.store.connect() as db:
        return opening_frozen.capture(db, START.replace(hour=11), 1, flat_history=True)


def test_shift_uses_only_sealed_inputs_and_is_not_an_available_primary(mixed_opening, marked, tmp_path):
    auto, _, _ = mixed_opening
    field = opening_activity_shift.FIELD
    with auto.service.store.connect() as db:
        inputs = opening_frozen.capture(db, START.replace(hour=11), 1, activity_shift=True)
        early = opening_frozen.capture(db, START.replace(minute=39), 1, activity_shift=True)
    assert 'activityShiftQuota' not in opening_frozen.compare(early)[0]
    assert 'activityQuotaVersion' not in early
    assert 'activityQuota' not in opening_frozen.compare(early)[0]
    assert 'activityShiftVersion' not in marked
    assert 'activityShift' not in opening_frozen.compare(marked)[0]['paired']
    item, = inputs['evidence']
    assert 'refit' not in item and 'historyOnly' not in item
    plan = item['plan']
    resolution = plan['activityModel']['shape']['resolution']
    assert resolution['activityShiftVersion'] == opening_activity_shift.VERSION
    assert field not in opening_direction.FIELDS
    assert field not in opening_direction.available_fields(plan['cohortModel'], plan['activityModel'], plan['model'])
    assert all(field in row and row['probability'] == row[opening_direction.BASE] for row in item['quotes'].values())
    report = inputs['report']
    assert report['activityShiftByStock'][0]['comparison']['samples'] == 2
    for part in report['groups']:
        assert part['accuracy']['activityShiftComparison']['previousField'] == opening_flat_history.FIELD
        assert 'activityShiftQuota' in part['windows'][0]
    result = cli.evaluate(inputs)
    group, = result['groups']
    assert group['mode'] == 'FROZEN_PAIR'
    assert {s['samples'] for s in group['paired'].values()} == {2}
    assert all(row['activityShift'] == item['quotes'][row['code']][field] for row in group['rows'])
    assert group['priceCheck']['scores']['activityShift'] == report['priceDirection']['scores'][field]
    for key in ('quotes', 'slots', 'replaced', 'incomplete', 'tied'):
        assert group['priceCheck']['activityShiftQuota'][key] == group['activityShiftQuota'][key]
    assert group['activityShiftQuota']['slots'] == sum(r['flatHistory'] > .5 for r in group['rows'])
    saved = tmp_path / 'shift.json'
    saved.write_text(json.dumps(result))
    rerun = cli.run(None, tmp_path, archive=saved, activity_shift=True)
    text = rerun.with_suffix('.md').read_text()
    assert json.loads(rerun.read_text()) == result and text == cli.markdown(result)
    assert '四种概率均取当天冻结值' in text and '量价条件修正 · 已冻结' in text
    assert '量价条件修正 · 事后试算' not in text
    assert '合并两档 · 原榜结算' in text and '合并两档 · 十点原价' in text
    assert '两档合并后' in text
    assert result['activityQuotaVersion'] == opening_liquidity.ACTIVITY_VERSION
    summary = group['activityQuota']
    assert summary == report['activityQuotaByStock'][0]['comparison']
    prices = group['priceCheck']
    for key in ('quotes', 'slots', 'days', 'tied', 'unanimousLists'):
        assert summary[key] == prices['activityQuota'][key]
    assert summary['samples'] == 2 and prices['activityQuota']['samples'] == 3
    assert prices['activityQuota']['primary']['correct'] == prices['scores']['primary']['correct']
    assert summary['primary']['correct'] == group['actual']['correct']
    for row, price_row in zip(group['rows'], prices['rows'], strict=True):
        assert row['code'] == price_row['code']
        assert row['liquidityScore'] == item['quotes'][row['code']]['liquidityScore']
        assert row['rotationSelected'] == price_row['rotationSelected']
    saved.write_text(json.dumps({**result, 'activityQuotaVersion': 'wrong'}))
    with pytest.raises(ValueError, match='Wrong version'):
        cli.run(None, tmp_path, archive=saved)
    with pytest.raises(ValueError, match='activity quota version'):
        cli.evaluate({**inputs, 'activityQuotaVersion': 'other'})
    with pytest.raises(ValueError, match='activity shift version'):
        opening_frozen.compare({**inputs, 'activityShiftVersion': 'unknown'})
    report['activityQuotaByStock'][0]['comparison']['slots'] += 1
    with pytest.raises(ValueError, match='does not match the sealed lists'):
        cli.evaluate(inputs)


def test_order_score_is_frozen_while_pooled_choices_wait_until_close(mixed_opening, evidence):
    auto, _, _ = mixed_opening
    item, = evidence['evidence']
    plan = item['plan']
    field = opening_liquidity.SCORE
    through = START.replace(hour=11)
    assert plan['activityModel']['shape']['resolution']['activityQuotaVersion'] == opening_liquidity.ACTIVITY_VERSION
    assert all(field in q for q in item['quotes'].values())
    assert field not in opening_direction.available_fields(plan['cohortModel'], plan['activityModel'], plan['model'])
    assert all(opening_liquidity.ROTATED not in q for q in item['quotes'].values())
    code, quote = next(iter(item['quotes'].items()))
    unsigned = {k: v for k, v in quote.items() if k not in ('fingerprint', field)}
    for bad in (unsigned, {**unsigned, field: quote[field] + .01}):
        assert not opening_window.verified_quote(plan, code, opening_window.seal(bad), through)
    altered = deepcopy(plan)
    altered.pop('fingerprint')
    calibration = altered['activityModel']['shape']['resolution']
    calibration['activityQuotaVersion'] = 'other'
    assert not opening_window.valid_plan(opening_window.seal(altered), DAY, through)
    calibration.pop('activityQuotaVersion')
    legacy = opening_window.seal(altered)
    assert opening_window.valid_plan(legacy, DAY, through)
    prior = {**unsigned, 'planId': legacy['fingerprint']}
    assert opening_window.verified_quote(legacy, code, opening_window.seal(prior), through)
    assert not opening_window.verified_quote(legacy, code, opening_window.seal({**prior, field: quote[field]}), through)
    with auto.service.store.connect() as db:
        early = opening_frozen.capture(db, START.replace(minute=39), 1)['report']
        ready = opening_frozen.capture(db, START.replace(minute=41), 1)['report']
    assert 'activityQuotaByStock' not in early
    assert all('rotationSelected' not in row for g in early['groups'] for w in g['windows'] for row in w['rows'])
    group, = evidence['report']['activityQuotaByStock']
    assert group['duplicates'] == 6 and group['conflicts'] == 0
    assert group['comparison']['quotes'] == 6 and group['comparison']['samples'] == 2
    day, = group['days']
    assert day['day'] == DAY and day['comparison'] == group['comparison']
    assert len(day['rows']) == 6 and all(r['cutoffs'] == ['14:30', '14:45'] for r in day['rows'])
    pending, = ready['activityQuotaByStock'][0]['days']
    assert all(r['status'] == 'PENDING' and 'actualMove' not in r for r in pending['rows'])
    assert [r['rotationSelected'] for r in day['rows']] == [r['rotationSelected'] for r in pending['rows']]
    assert ready['activityQuotaByStock'][0]['comparison']['samples'] == 0
    snapshots = []
    for r in (ready, evidence['report']):
        decisions = {}
        for part in r['groups']:
            for row in part['windows'][0]['rows']:
                if row['status'] != 'NO_QUOTE':
                    decisions.setdefault(row['code'], set()).add(row['rotationSelected'])
        assert len(decisions) == 6 and all(len(calls) == 1 for calls in decisions.values())
        assert sum(True in values for values in decisions.values()) == group['comparison']['slots']
        snapshots.append(decisions)
    assert snapshots[0] == snapshots[1]
    windows = deepcopy([w for group in evidence['report']['groups'] for w in group['windows']])
    settled = next(r for r in windows[0]['rows'] if r['status'] == 'SETTLED')
    settled['actualMove'] += .01
    conflict, = opening_frozen.opening_review.activity_quota_by_stock(windows)
    assert conflict['conflicts'] == 1 and conflict['comparison']['samples'] == 1
    disputed = next(r for r in conflict['days'][0]['rows'] if r['code'] == settled['code'])
    assert disputed['status'] == 'CONFLICT' and 'actualMove' not in disputed and 'verified' not in disputed
    assert conflict['comparison']['slots'] == group['comparison']['slots']
    settled['status'] = 'MISSING_EXIT'
    recovered, = opening_frozen.opening_review.activity_quota_by_stock(windows)
    assert recovered == group
    windows[0]['costBps'] = 35
    standard, other = opening_frozen.opening_review.activity_quota_by_stock(windows)
    assert (standard['costBps'], other['costBps']) == (20, 35)
    assert standard['comparison']['samples'] == 2 and other['comparison']['samples'] == 1
    assert all(r['cutoffs'] == [windows[0]['cutoff']] for r in other['days'][0]['rows'])


def test_shift_rejects_removed_or_changed_quoted_values_and_invalid_plan_versions(evidence):
    item, = evidence['evidence']
    plan = item['plan']
    field = opening_activity_shift.FIELD
    code, quote = next(iter(item['quotes'].items()))
    through = START.replace(hour=11)
    without = {k: v for k, v in quote.items() if k not in ('fingerprint', field)}
    assert not opening_window.verified_quote(plan, code, opening_window.seal(without), through)
    changed = opening_window.seal({**without, field: quote[field] + .001})
    assert not opening_window.verified_quote(plan, code, changed, through)
    for bad in ['next', None]:
        altered = deepcopy(plan)
        altered.pop('fingerprint')
        altered['activityModel']['shape']['resolution']['activityShiftVersion'] = bad
        assert not opening_window.valid_plan(opening_window.seal(altered), DAY, through)
    altered = deepcopy(plan)
    altered.pop('fingerprint')
    altered['directionSelection']['field'] = field
    assert not opening_window.valid_plan(opening_window.seal(altered), DAY, through)
    altered = deepcopy(plan)
    altered.pop('fingerprint')
    altered['activityModel']['shape']['resolution'].pop('flatHistory')
    assert not opening_window.valid_plan(opening_window.seal(altered), DAY, through)


def test_pre_shift_plan_reuses_its_flat_probabilities_without_refit(mixed_opening, evidence, monkeypatch):
    auto, _, _ = mixed_opening
    item, = evidence['evidence']
    plan = item['plan']
    plan['activityModel']['shape']['resolution'].pop('activityShiftVersion')
    plan['activityModel']['shape']['resolution'].pop('activityQuotaVersion')
    old = opening_window.seal({k: v for k, v in plan.items() if k != 'fingerprint'})
    auto.store.put(opening_window.plan_key(DAY), old)
    for code, quote in item['quotes'].items():
        unsigned = {k: v for k, v in quote.items()
                    if k not in ('fingerprint', opening_activity_shift.FIELD, opening_liquidity.SCORE)}
        prior = opening_window.seal({**unsigned, 'planId': old['fingerprint']})
        auto.store.put(opening_window.quote_key(DAY, code), prior)

    def forbid_refit(*args):
        pytest.fail('Rebuilt a sealed flat history or forecast')

    monkeypatch.setattr(opening_window, 'prepare', forbid_refit)
    monkeypatch.setattr(opening_flat_history, 'freeze', forbid_refit)
    with auto.service.store.connect() as db:
        inputs = opening_frozen.capture(db, START.replace(hour=11), 1, activity_shift=True)
    assert 'activityShiftByStock' not in inputs['report']
    result = cli.evaluate(inputs)
    group, = result['groups']
    assert group['mode'] == 'SHIFT_ON_FROZEN_HISTORY'
    assert 'activityQuota' not in group and 'activityQuotaVersion' not in result
    for row in group['rows']:
        expected = item['quotes'][row['code']]
        assert row['flatHistory'] == expected[opening_flat_history.FIELD]
        assert row['activityShift'] == expected[opening_activity_shift.FIELD]
    assert '仅补算量价条件修正' in cli.markdown(result)
    assert '四种概率均取当天冻结值' not in cli.markdown(result)


def test_prices_keep_trade_disagreements_and_missing_slots_and_reproduce_offline(marked, tmp_path):
    original = deepcopy(marked)
    result = cli.evaluate(marked)
    assert marked == original
    group, = result['groups']
    check = group['priceCheck']
    assert group['actual']['samples'] == group['actual']['up'] == 2
    assert check['quotes'] == 6 and check['samples'] == 3
    assert check['directionChanges'] == check['onePrice'] == check['invalid'] == 1
    assert check['withoutTradeLabel'] == check['missing'] == 2
    assert not check['verifiedScores']
    assert set(check['scores']) == {'primary', 'trial', 'flatHistory'}
    assert all(s['samples'] == 3 and s['up'] == 2 for s in check['scores'].values())
    assert check['scores']['flatHistory'] == marked['report']['priceDirection']['scores'][opening_flat_history.FIELD]
    for field in ('quotes', 'slots', 'replaced', 'tied', 'incomplete'):
        assert check['flatHistoryQuota'][field] == group['flatHistoryQuota'][field]
    assert {r['code'] for r in check['rows'] if r.get('directionChanged')} == {CODES[-1]}
    assert all('actualMove' not in r for r in check['rows'])
    text = cli.markdown(result)
    assert '当天冻结的十点价格' in text
    assert f'{CODES[-1]} | 11.00 | 11.00 | 未涨 | 方向相反' in text
    assert f'{CODES[2]} | 11.00 | 11.50 | 上涨 | 无有效结算' in text
    archive = tmp_path / 'prices.json'
    archive.write_text(json.dumps(result))
    rerun = cli.run(None, tmp_path, archive=archive)
    assert json.loads(rerun.read_text()) == result and rerun.with_suffix('.md').read_text() == text


def test_price_direction_requires_a_matching_seal_and_one_row_per_frozen_quote(marked):
    with pytest.raises(ValueError, match='price comparison version'):
        opening_frozen.compare({**marked, 'priceComparisonVersion': 'other'})
    records = marked['report']['priceDirection']['rows']
    records.append(records[0])
    with pytest.raises(ValueError, match='Duplicate frozen price'):
        opening_frozen.compare(marked)
    records.pop()
    last = records.pop()
    with pytest.raises(ValueError, match='Missing frozen price'):
        opening_frozen.compare(marked)
    records.append(last)
    flat = next(r for r in records if r['code'] == CODES[-1])
    flat['up'] = True
    with pytest.raises(ValueError, match='does not match the frozen bars'):
        opening_frozen.compare(marked)
    flat['up'] = False
    marks = marked['evidence'][0]['priceMarks']
    marks[CODES[-1]]['bar']['amount'] += 1
    with pytest.raises(ValueError, match='Invalid frozen price mark'):
        opening_frozen.compare(marked)


def test_price_audit_separates_ex_dates_and_shows_only_verified_pairs_in_subgroup(mixed_opening, marked):
    auto, _, _ = mixed_opening
    at = START + timedelta(days=1)
    for code in (CODES[-1], CODES[2]):
        ActionVerificationStore(auto.service.store).save({
            'status': 'COVERED', 'instrumentCode': code, 'source': BaostockActionProvider.source,
            'fromDate': DAY, 'throughDate': DAY, 'exDates': [DAY] if code == CODES[2] else []}, at)
    with auto.service.store.connect() as db:
        inputs = opening_frozen.capture(db, at + timedelta(seconds=1), 2, flat_history=True)
    group, = opening_frozen.compare(inputs)
    check = group['priceCheck']
    assert check['exDates'] == check['verified'] == 1 and check['samples'] == 2
    assert check['flatHistoryQuota']['quotes'] == 6
    assert check['verifiedScores']['flatHistory']['samples'] == 1
    assert check['verifiedScores']['flatHistory']['up'] == 0


def test_price_quota_compares_swaps_before_excluding_unpriced_or_unpaired_stocks(marked):
    through = START.replace(hour=11)
    prices = opening_frozen_prices.index(marked, through)
    rows = [{'day': DAY, 'code': CODES[0], 'primary': .6, 'trial': .55, 'flatHistory': .4, 'up': True},
            {'day': DAY, 'code': CODES[2], 'primary': .6, 'trial': .49, 'flatHistory': .49},
            {'day': DAY, 'code': CODES[-1], 'primary': .6, 'trial': .3, 'flatHistory': .3}]
    fields = ('primary', 'trial', 'flatHistory')
    check = opening_frozen_prices.compare(rows, prices, fields, quota=True)
    quota = check['flatHistoryQuota']
    assert quota['slots'] == quota['replaced'] == quota['baseMissing'] == quota['trialUp'] == 1
    assert quota['minGain'] == 0 and quota['maxGain'] == 1
    assert check['scores']['primary']['samples'] == 2
    rows[-1]['flatHistory'] = None
    partial = opening_frozen_prices.compare(rows, prices, fields, quota=True)
    assert partial['flatHistoryQuota']['incomplete'] == 1
    assert partial['samples'] == 2 and {s['samples'] for s in partial['scores'].values()} == {1}


def test_flat_counts_as_non_rise_and_rounded_probabilities_still_show_the_call():
    assert cli._probability({'primary': .5, 'up': False}, 'primary') == '50.00% · 命中'
    assert cli._probability({'primary': .5000001, 'up': False}, 'primary') == '>50.00% · 误报'
    assert cli._probability({'primary': .4999999}, 'primary') == '<50.00% · 未涨'
    assert cli._probability({'primary': None}, 'primary') == '无试验'
