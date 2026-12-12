from datetime import datetime
import json
import sqlite3

import pytest

from finscope_market_data.overnight import staged_forecast
from finscope_market_data.overnight.direction_blend import blend, experts
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.v2_evaluation import (
    direction_errors, direction_summary, frozen, rankings, top_three_direction,
)
from finscope_market_data.overnight.v2_evidence import DIRECTION, first_labels
from finscope_market_data.overnight.v2_ranking import MIN_DAYS, VERSION, study
from test_overnight_v2 import panel


def test_only_comparable_forecasts_vote_and_prior_is_not_a_stock_forecast():
    item = {'target': TARGET, 'referencePrice': 10, 'referenceAt': '2026-09-09T14:30:00',
            'upProbability': .66, 'status': 'SHADOW'}
    direction = {**item, 'challenger': {**item, 'referencePrice': 11},
                 'freshModels': [{**item, 'group': 'INDEX', 'upProbability': .45},
                                 {**item, 'group': 'CALIBRATED', 'selectedModel': 'PRIOR'}]}
    assert experts(direction) == {'original': .66, 'index': .45}
    direction['challenger'] = {**item, 'referenceAt': '2026-09-09T15:00:00'}
    direction['freshModels'][0]['upProbability'] = float('nan')
    assert not experts({**direction, 'assessmentStatus': 'BASELINE_ONLY'})


def test_blend_has_one_vote_per_day_and_includes_fallback_in_actual_errors():
    item = {'reportId': 'a', 'code': 'A', 'experts': {'original': .3, 'context': .8}, 'up': .3,
            'labels': {DIRECTION: ('2026-09-02T15:01', 1)}}
    single = {**item, 'code': 'B', 'reportId': 'b', 'experts': {'index': .9}}
    above = (item, 1, '2026-09-02T15:01')
    below = (item, 0, '2026-09-03T15:01')
    a = blend([[above] * 10, [below]], [item, single], 2)
    b = blend([[above], [below]], [item, single], 2)
    assert a['weights'] == pytest.approx(b['weights'])
    assert a['rows'][1]['fallback'] and a['rows'][1]['calibrated'] == .3
    assert 'rows' not in blend([[above]], [item], 2)
    errors = direction_errors([item, single], a['rows'])
    summary = direction_summary('15:00', [errors], [])
    assert summary['count'] == 2 and summary['fallback'] == 1
    assert summary['originalRecall'] == 0 and summary['recallDays'] == 1
    assert direction_summary('15:00', [[{**errors[0], 'actualUp': 0}]], [])['shadowRecall'] is None


def test_no_substitution_in_upside_ranking_and_no_prior_only_picks():
    rows = panel()['2026-09-01', '14:30']
    estimates = [{'code': r['code'], 'reportId': r['reportId'], 'calibrated': 1 - r['up']} for r in rows]
    rows[-1]['priorOnly'] = True
    rows[0]['labels'] = {}
    pair = top_three_direction(rows, estimates)
    assert pair == {'original': ['8', '7', '6'], 'selected': ['0', '1', '2']}
    estimates[0]['reportId'] = 'wrong'
    assert top_three_direction(rows, estimates)['selectedUp'] == 0


def test_stages_use_only_mature_labels_and_identical_entries():
    data = panel()
    now = datetime(2026, 9, 10, 14, 30)
    for group in data.values():
        for r in group:
            r.update(entryPrices={'OPEN': 10., 'CLOSE': 10.}, experts={'original': r['up'], 'index': .55})
    live = data['2026-09-09', '14:30']
    result = study(data, now, live, 20)['staged']
    close = result['targets']['CLOSE']
    assert close['days'] == MIN_DAYS and close['through'] < now.isoformat()
    for row in close['rows']:
        assert row['expected'] == pytest.approx(row['opening'] + row['increment'])
    assert set(rankings('CLOSE', {}, result)) == {'gap', 'staged', 'selected'}
    assert 'gap' not in rankings('OPEN', {}, result)
    for r in live:
        r['labels'] = {'OPEN': (now.isoformat(), 1234)}
    assert study(data, now, live, 20)['staged'] == result
    for r in data['2026-09-01', '14:30']:
        r['entryPrices']['CLOSE'] = 11
    modified = study(data, now, live, 20)['staged']
    assert 'rows' not in modified['targets']['CLOSE']
    assert modified['targets']['OPEN'] == result['targets']['OPEN']
    for r in data['2026-09-02', '14:30']:
        r['labels']['OPEN'] = (now.isoformat(), .01)
    assert study(data, now, live, 20)['staged']['targets']['CLOSE']['days'] == MIN_DAYS - 2


def test_first_label_keeps_the_price_from_the_same_publication():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_outcome(prediction_id, observed_at, payload)')
    for time, value in [('09:36', 10), ('10:01', 11)]:
        targets = [{'target': 'OPEN', 'actualNetReturn': .01, 'proxyEntryPrice': value}]
        db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)',
                   ('a', '2026-09-09T' + time, json.dumps({'targets': targets})))
    prices = {}
    first_labels(db, {'id': 'a', 'targetDate': '2026-09-09'}, datetime(2026, 9, 10), entry_prices=prices)
    assert prices == {'OPEN': 10}
    db.close()


def test_context_arriving_after_cutoff_is_never_retrofitted():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_context_snapshot(signal_date, cutoff, received_at, payload)')
    day = '2026-09-09'
    received = day + 'T14:25:00'
    quote = {'observedAt': day + 'T14:20:01', 'receivedAt': received, 'return': .01, 'drawdown': -.02}
    market = {'quality': 'SUFFICIENT', 'expectedSymbols': 1000, 'protocol': staged_forecast.PROTOCOL,
              'quotes': {str(i): quote for i in range(1000)}, 'observedAt': day + 'T14:20:00', 'receivedAt': received}
    market['quotes']['1'] = {**quote, 'receivedAt': day + 'T14:31:00'}
    payload = {'market': market, 'receivedAt': received, 'signalDate': day, 'cutoff': '14:30'}
    db.execute('INSERT INTO overnight_context_snapshot VALUES(?,?,?,?)', (day, '14:30', received, json.dumps(payload)))
    rows = [{'code': '0'}, {'code': '1'}]
    staged_forecast.enrich(db, {(day, '14:30'): rows})
    assert rows[0]['market']['breadth'] == 1 and 'market' not in rows[1]
    db.execute('UPDATE overnight_context_snapshot SET received_at=?', (day + 'T14:31:00',))
    next_row = {'code': '0'}
    staged_forecast.enrich(db, {(day, '14:30'): [next_row]})
    assert 'market' not in next_row
    db.close()


def test_second_scan_reads_source_from_verified_market_and_accepts_legacy_quotes():
    day = '2026-12-10'
    received = day + 'T14:35:40'
    quote = {'observedAt': day + 'T14:35:26', 'receivedAt': received, 'return': .01, 'drawdown': -.02}
    market = {'quality': 'SUFFICIENT', 'expectedSymbols': 1000, 'protocol': staged_forecast.PROTOCOL,
              'source': 'TENCENT_BATCH_A_SPOT', 'quotes': {str(i): quote for i in range(1000)},
              'observedAt': day + 'T14:35:00', 'receivedAt': received}
    market['quotes']['1'] = {**quote, 'price': 10., 'amount': 1e8}
    payload = {'market': market, 'receivedAt': received, 'signalDate': day, 'cutoff': '14:45'}
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_context_snapshot(signal_date, cutoff, received_at, payload)')
    db.execute('INSERT INTO overnight_context_snapshot VALUES(?,?,?,?)', (day, '14:45', received, json.dumps(payload)))
    rows = [{'code': '0'}, {'code': '1'}]
    staged_forecast.enrich(db, {(day, '14:45'): rows})
    db.close()
    assert rows[0]['scanQuote']['amount'] is None and rows[0]['market']['breadth'] == 1
    assert rows[1]['scanQuote'] == {'source': market['source'], 'at': quote['observedAt'], 'receivedAt': received,
                                    'return': .01, 'price': 10., 'amount': 1e8}


def test_old_late_and_missing_stages_cannot_enter_forward_summary():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key, payload)')
    for day, version, time in [('07', 'old', '14:31'), ('08', staged_forecast.VERSION, '14:35'),
                               ('09', staged_forecast.VERSION, '14:32')]:
        date = '2026-09-' + day
        prediction = {'version': VERSION, 'asOf': date + 'T14:30:00', 'origin': 'FORWARD',
                      'computedAt': date + 'T' + time, 'staged': {'version': version}}
        job = {'phase': 'PREDICT', 'finishedAt': date + 'T14:35:05', 'shadowStudy': prediction,
               'signalDate': date, 'cutoff': '14:30', 'mode': 'TAIL_ENTRY'}
        db.execute('INSERT INTO overnight_automation_job VALUES(?,?)', (date + '|TAIL|14:30', json.dumps(job)))
    studies = frozen(db, datetime(2026, 9, 10))
    assert [d for (d, _), s in studies.items() if 'staged' in s] == ['2026-09-09']
    assert len(studies) == 3
    db.close()


def test_staged_failure_preserves_v2(monkeypatch):
    def fail(*args):
        raise ValueError('corrupt input')
    monkeypatch.setattr(staged_forecast, 'predict', fail)
    data = panel()
    result = study(data, datetime(2026, 9, 10, 14, 30), data['2026-09-09', '14:30'], 20)
    assert result['stagedError'] == 'ValueError'
    assert result['targets']['OPEN']['rows'] and result['direction']['rows']
