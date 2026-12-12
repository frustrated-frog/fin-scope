from copy import deepcopy
from datetime import datetime
import json

import pytest

from finscope_market_data.overnight import distribution_review, loss_guard as guard, loss_review as review
from finscope_market_data.overnight.v2_evaluation import frozen
from finscope_market_data.overnight.v2_ranking import MIN_DAYS, study
from test_overnight_automation import flow
from test_overnight_v2 import panel

NOW = datetime(2026, 9, 10, 14, 30)
DAY = str(NOW.date())


def data_for(slot='14:30'):
    data = {(day, slot): group for (day, _), group in panel().items()}
    for group in data.values():
        for i, r in enumerate(group):
            r['labels'][guard.TARGET] = r['labels']['OPEN']
            r['lane'] = 'MOMENTUM' if i < 6 else 'BROAD_RESEARCH'
    return data, deepcopy(data['2026-09-09', slot])


def entry_for(value, live, slot='14:30'):
    entry = {'day': DAY, 'cutoff': slot, 'study': value}
    distribution_review.attach(entry, live)
    review.attach(entry)
    return entry


def test_guard_is_pre_outcome_day_balanced_and_ignores_unpublished_labels():
    data, live = data_for()
    first = study(data, NOW, live, 20)
    new = first['lossGuard']
    assert new['status'] == 'READY' and new['days'] == MIN_DAYS
    assert new['through'] < NOW.isoformat() and new['prior'] == pytest.approx(.4)
    assert all(0 < r['direct'] < 1 and 'actual' not in r for r in new['rows'])
    assert all(len(set(codes)) == 3 for codes in new['lists'].values())
    for r in live:
        r['labels'][guard.TARGET] = (DAY + 'T10:00', -1)
    for r in data['2026-09-09', '14:30']:
        r['labels'][guard.TARGET] = (NOW.isoformat(), 1)
    assert study(data, NOW, live, 20)['lossGuard'] == new
    assert study(data, NOW, live, 30)['lossGuard']['status'] == 'INSUFFICIENT'
    for group in data.values():
        for r in group:
            r['labels'][guard.TARGET] = (r['labels'][guard.TARGET][0], -.02)
    assert study(data, NOW, live, 20)['lossGuard']['status'] == 'ONE_CLASS'


def test_at_most_one_replacement_excludes_prior_and_respects_strict_thresholds():
    rows = [{'code': str(i), 'direction': 1 - i / 10, 'score': i, 'direct': risk, 'loss': .3}
            for i, risk in enumerate([.9, .8, .45, .5, .15, .1])]
    rows.append({'code': 'prior', 'direction': None, 'score': 12, 'direct': 0, 'loss': 0})
    lists = guard.plan(rows, .4)
    assert lists['direction'] == lists['distributionSwap'] == ['0', '1', '2']
    assert lists['directSwap'] == ['1', '2', '4']
    assert lists['score'] == ['5', '4', '3']
    assert guard.plan(rows, .9)['directSwap'] == lists['direction']
    assert guard.plan(rows, .1)['directSwap'] == lists['direction']
    assert guard.plan(rows[:2], .4) is None


def test_invalid_fingerprint_cost_time_and_duplicate_code_cannot_enter_review():
    data, live = data_for()
    study_data = study(data, NOW, live, 20)
    dist = study_data['distribution']
    original = study_data['lossGuard']
    assert guard.valid(original, dist, (DAY, '14:30'), 20)
    assert not guard.valid(original, dist, (DAY, '14:45'), 20)
    assert not guard.valid(original, dist, (DAY, '14:30'), 30)
    for field, value in [('version', 'old'), ('through', NOW.isoformat()), ('lists', {}), ('days', 1),
                         ('rows', original['rows'][:-1] + [original['rows'][0]])]:
        changed = {**original, field: value}
        changed['fingerprint'] = guard.return_distribution.digest({k: v for k, v in changed.items() if k != 'fingerprint'})
        assert not guard.valid(changed, dist, (DAY, '14:30'), 20)
    broken = deepcopy(study_data)
    broken['lossGuard']['rows'][0]['direct'] = .9999
    entry = entry_for(broken, live)
    assert entry['lossGuardError'] == 'INVALID_EVIDENCE' and 'lossReview' not in entry
    assert 'distributionReview' in entry


def test_missing_top_does_not_cancel_execution_or_backfill_any_list(monkeypatch):
    data, live = data_for()
    value = study(data, NOW, live, 20)
    live[-1]['labels'].pop(guard.TARGET)
    entry = entry_for(value, live)
    assert entry['lossReview']['missing'] == ['9']
    orders = []

    def capture(db, schedule, cutoff, capital, through):
        orders.append(schedule[DAY])

    monkeypatch.setattr(distribution_review, 'simulate', capture)
    result, books = review.summarize(None, [entry], NOW)
    group = result['groups'][0]
    assert group['samples'] == 9 and group['predictions'] == 10
    assert group['comparison'] == {'windows': 1, 'paired': 0, 'daily': []}
    assert not books and orders[0] == ['9', '8', '7'] and len(orders) == 8


def test_joint_daily_effect_and_loss_counts_include_missed_winners():
    lists = {k: ['a', 'b', 'c'] for k in guard.METHODS}
    lists['directSwap'] = ['a', 'b', 'd']
    days = []
    for i, gain in enumerate([.04, -.05]):
        records = [{'code': code, 'actual': v} for code, v in zip('abcd', [-.02, 0., gain, -.01])]
        days.append({'day': str(i), 'lists': lists, 'records': records, 'missing': []})
    summary = review.comparison(days)
    arm = summary['arms']['directSwap']
    assert (summary['paired'], arm['changed'], arm['wins']) == (2, 2, 1)
    assert (arm['losses'], arm['removedLoss'], arm['removedUp'], arm['addedLoss']) == (2, 1, 1, 0)
    assert summary['arms']['direction']['severe'] == 1
    assert arm['withoutBest'] == pytest.approx(-.05 / 3)
    assert arm['withoutWorst'] == pytest.approx(.04 / 3)


def test_holdings_match_single_and_batch_and_never_generate_buy_orders():
    data, live = data_for('15:00')
    now = NOW.replace(hour=15, minute=0)
    batch = study(data, now, live, 20)
    single = [study(data, now, [r], 20) for r in live]
    merged = {'holdingDistributions': [v['distribution'] for v in single],
              'holdingLossGuards': [(v['lossGuard'], v['distribution']) for v in single]}
    assert all('lists' not in item['lossGuard'] for item in single)
    one = entry_for(merged, live, '15:00')
    full = entry_for(batch, live, '15:00')
    assert one['lossReview'] == full['lossReview']
    result, books = review.summarize(None, [one], now)
    group = result['groups'][0]
    assert not books and 'comparison' not in group
    assert group['samples'] == 10 and group['actual'] == .4
    assert {b['kind'] for b in group['buckets']} == {'risk'}


def test_only_on_time_forward_records_qualify(flow):
    auto = flow[0]
    data, live = data_for()
    study_data = study(data, NOW, live, 20)
    study_data.update(origin='FORWARD', computedAt=DAY + 'T14:32:00')
    job = auto.store.claim(f'{DAY}|TAIL|14:30', NOW, {'phase': 'PREDICT', 'signalDate': DAY,
                           'cutoff': '14:30', 'mode': 'TAIL_ENTRY'})
    auto.store.finish(job, NOW.replace(minute=35), status='COMPLETED', shadowStudy=study_data)
    with auto.service.store.connect() as db:
        assert entry_for(frozen(db, NOW.replace(hour=16))[DAY, '14:30'], live)['lossReview']['lists']
        raw = json.loads(db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (job['key'],)).fetchone()[0])
        raw['shadowStudy']['computedAt'] = DAY + 'T14:35:00'
        db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?', (json.dumps(raw), job['key']))
        late = frozen(db, NOW.replace(hour=16))[DAY, '14:30']
        assert 'lossGuard' not in late and 'distribution' not in late


def test_classifier_failure_leaves_original_distribution_usable(monkeypatch):
    def unavailable(*args):
        raise ValueError('unavailable')

    data, live = data_for()
    monkeypatch.setattr(guard, 'predict', unavailable)
    result = study(data, NOW, live, 20)
    assert result['lossGuardError'] == 'ValueError' and 'lossGuard' not in result
    assert result['distribution']['targets'][guard.TARGET]['rows']


def test_source_contrasts_require_both_lanes_and_full_prices_on_each_equal_weight_day():
    def day(momentum, broad, strength):
        return {'records': [{'lane': lane, 'actual': x}
                            for lane, values in [('MOMENTUM', momentum), ('BROAD_RESEARCH', broad),
                                                 ('PRICE_STRENGTH', strength)] for x in values]}

    windows = [day([.05, .01], [.01], [None]), day([-.05], [.02, .04], []),
               day([.08, None], [.01], []), day([.5], [], [.08])]
    first, second = review.paired_sources(windows)
    assert (first['windows'], first['paired'], first['wins']) == (3, 2, 1)
    assert first['net'] == pytest.approx(-.01)
    assert first['base'] == pytest.approx(.02)
    assert first['severeGap'] == pytest.approx(.5)
    assert first['withoutBest'] == pytest.approx(-.08)
    assert second == {'name': 'PRICE_STRENGTH', 'baseline': 'BROAD_RESEARCH', 'paired': 0, 'windows': 1}
    assert review.paired_sources([windows[-1]]) == []
