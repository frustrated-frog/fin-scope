from copy import deepcopy
from datetime import datetime
import json

import numpy as np
import pytest

from finscope_market_data.overnight import distribution_review as review, return_distribution as model
from finscope_market_data.overnight.v2_evaluation import frozen
from finscope_market_data.overnight.v2_ranking import MIN_DAYS, VERSION, study
from test_overnight_automation import flow
from test_overnight_v2 import panel

NOW = datetime(2026, 9, 10, 14, 30)
KEY = ('2026-09-10', '14:30')


def test_weighted_quantiles_profit_loss_and_expected_excess_loss_are_coherent():
    values = np.array([.07, -.06, -.02, 0.])
    r = model.describe(values, np.array([.21, .12, .23, .44]))
    assert (r['p10'], r['median'], r['p90']) == (-.06, 0, .07)
    assert r['profit'] == .21 and r['loss'] == pytest.approx(.35)
    assert r['downside'] == pytest.approx(.04 * .12)
    assert r['score'] == r['expected'] - r['downside']
    assert review.losses(r, -.02)['lossBrier'] == pytest.approx(.65**2)


def test_future_results_cost_and_unpublished_labels_cannot_affect_estimates():
    data = panel()
    live = deepcopy(data['2026-09-09', '14:30'])
    first = study(data, NOW, live, 20)['distribution']
    assert model.valid(first, KEY, 20) and not model.valid(first, KEY, 10)
    assert not model.valid(first, (KEY[0], '14:45'), 20)
    fit = first['targets']['OPEN']
    assert fit['days'] == MIN_DAYS and fit['through'] < NOW.isoformat()
    assert len(fit['rows']) == len(live) and 'rows' not in first['targets']['10:00']
    assert len({r['expected'] for r in fit['rows']}) > 1
    assert all(r['p10'] <= r['median'] <= r['p90'] and r['loss'] + r['profit'] <= 1.00000001 for r in fit['rows'])
    data['2026-09-09', '14:30'][0]['labels']['OPEN'] = NOW.isoformat(), 1.
    live[0]['labels'] = {}
    assert study(data, NOW, live, 20)['distribution'] == first
    assert 'rows' not in study(data, NOW, live, 10)['distribution']['targets']['OPEN']
    fit['rows'][0]['expected'] = 42
    assert not model.valid(first, KEY, 20)


def test_holding_study_same_single_and_batch_no_tail_rank_or_ledger():
    data = {(day, '15:00'): group[:4] for (day, _), group in panel().items()}
    now = NOW.replace(hour=15, minute=0)
    live = data['2026-09-09', '15:00']
    batch = study(data, now, live, 20)
    assert batch['targets'] == {} and not batch['staged']['targets']
    values = [study(data, now, [row], 20)['distribution'] for row in live]
    merged = {'day': KEY[0], 'cutoff': '15:00', 'study': {'holdingDistributions': values}}
    review.attach(merged, live)
    result = merged['distributionReview']['targets']['OPEN']
    assert len(result['errors']) == 4 and 'pairs' not in result
    assert all(fit['targets']['OPEN']['rows'][0] in batch['distribution']['targets']['OPEN']['rows']
               for fit in values)
    summary, books = review.summarize(None, [merged], now)
    assert not books and len(summary['groups']) == 2
    assert summary['groups'][0]['samples'] == 4 and 'ranks' not in summary['groups'][0]
    assert json.dumps(summary, allow_nan=False)


def test_all_lists_are_fixed_before_matching_prices_and_missing_top_is_never_replaced():
    rows = [{'code': str(i), 'direction': i / 10, 'expected': -i, 'score': -abs(i-2)} for i in range(6)]
    rows[-1]['direction'] = None
    order = review.rankings(rows)
    assert all('5' not in codes for codes in order.values())
    assert order['direction'][0] == '4' and order['expected'][0] == '0' and order['score'][0] == '2'
    prices = {'1': .7, '2': .03, '3': .02, '4': -.02}
    missing = review.paired(order, prices, 1)
    assert missing['missing'] == ['0'] and missing['lists']['expected'] == ['0']
    assert not review.paired(order, prices, 6)
    result = review.paired(order, {**prices, '0': -.1}, 1)
    data = review.rank_summary([(None, {'pairs': {'1': v}}) for v in [missing, result]], 1)
    assert data['windows'] == 2 and data['paired'] == 1
    assert data['direction']['loss'] == data['score']['wins'] == 1
    assert data['score']['withoutBest'] is None


def test_forward_must_match_report_cohort_cost_version_and_clock(flow):
    auto, _, _, _ = flow
    data = panel()
    live = data['2026-09-09', '14:30']
    value = study(data, NOW, live, 20)
    value.update(version=VERSION, origin='FORWARD', computedAt='2026-09-10T14:32:00')
    job = auto.store.claim('2026-09-10|TAIL|14:30', NOW, {'phase': 'PREDICT', 'signalDate': KEY[0],
            'cutoff': KEY[1], 'mode': 'TAIL_ENTRY'})
    auto.store.finish(job, NOW.replace(minute=33), status='COMPLETED', shadowStudy=value)
    with auto.service.store.connect() as db:
        original = frozen(db, NOW.replace(hour=16))[KEY]
        raw = json.loads(db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (job['key'],)).fetchone()[0])
        raw['shadowStudy']['computedAt'] = '2026-09-10T14:35:00'
        db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?', (json.dumps(raw), job['key']))
        assert 'distribution' not in frozen(db, NOW.replace(hour=16))[KEY]
    for rows in [live, live[1:], [{**live[0], 'reportId': 'different'}, *live[1:]]]:
        entry = {'study': original, 'day': KEY[0], 'cutoff': KEY[1]}
        review.attach(entry, rows)
        assert ('distributionReview' in entry) == (rows == live)


def test_failure_of_new_fit_leaves_original_ranking_intact(monkeypatch):
    data = panel()
    def fail(*args):
        raise ValueError('broken sample')
    monkeypatch.setattr(model, 'predict', fail)
    result = study(data, NOW, data['2026-09-09', '14:30'], 20)
    assert result['distributionError'] == 'ValueError' and result['targets']['OPEN']['rows']
