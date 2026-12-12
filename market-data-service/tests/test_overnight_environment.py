from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import json
import sqlite3

import pytest

from finscope_market_data.overnight import environment, staged_forecast
from finscope_market_data.overnight.v2_evaluation import environment_comparison, environment_summary, frozen
from finscope_market_data.overnight.v2_evidence import DIRECTION
from finscope_market_data.overnight.v2_ranking import MIN_DAYS, VERSION, study
from test_overnight_v2 import panel


def sample(cutoff='14:30'):
    data = {}
    for (day, _), rows in panel().items():
        if day == '2026-09-09':
            day = '2026-09-10'
        data[day, cutoff] = rows
        for j, r in enumerate(rows):
            r['tape'] = {'regime': 'MIXED', 'receivedAt': day + 'T14:22:00', 'fingerprint': day}
            r['industry'] = {'tone': 'LEADING' if j > 4 else 'LAGGING'}
            r['lane'] = 'MOMENTUM' if j % 2 else 'BROAD_RESEARCH'
            r['baseNet'] = -.0001 * j
            r['forecasts']['10:00'] = {'JOINT': r['baseNet']}
            r['labels']['10:00'] = r['labels']['OPEN']
    return data, data[day, cutoff], datetime.fromisoformat(day + 'T' + cutoff)


@pytest.mark.parametrize('breadth,expected', [(.4, 'BROAD_DOWN'), (.41, 'MIXED'), (.60, 'BROAD_UP')])
def test_regime_and_industry_exclude_self_and_unknown_companies(breadth, expected):
    codes = [f'60000{i}' for i in range(6)]
    tape = {'receivedAt': '2026-09-01T14:29', 'signalDate': '2026-09-01',
            'memberships': [{'industry': '881001', 'available_on': '2026-09-01', 'codes': codes}]}
    quotes = {code + '.SH': {'return': .02} for code in codes}
    quotes['600000.SH']['return'] = -.1
    rows = [{'code': '600000.SH'}, {'code': 'other'}]
    environment.attach(tape, quotes, rows, .01, breadth)
    assert rows[0]['tape']['regime'] == expected
    assert rows[0]['industry']['tone'] == 'LEADING'
    assert rows[0]['industry']['peers'] == 5 and rows[0]['industry']['mean'] == pytest.approx(.02)
    assert rows[1]['industry'] is None


def test_balanced_days_and_no_source_effect_without_a_same_day_comparison():
    _, live, _ = sample()
    row = live[0]
    win, loss = (row, 1, 'a'), (row, 0, 'b')
    many = environment.estimate([[win] * 20, [loss]], True, 1)
    few = environment.estimate([[win], [loss]], True, 1)
    assert many['market']['MIXED']['delta'] == pytest.approx(few['market']['MIXED']['delta'])
    assert many['lane'] == many['industry'] == {}


def test_fits_only_use_mature_days_and_leave_unknown_effects_at_zero():
    data, live, decision = sample()
    live[0].update(industry=None, lane='UNSEEN')
    result = study(data, decision, live, 20)['environment']
    assert result['directionFit']['days'] == result['rankFit']['days'] == MIN_DAYS
    first = result['rows'][0]
    assert first['calibrated'] == first['industryUp'] == first['marketUp']
    assert first['score'] == first['industryScore'] == live[0]['baseNet']
    assert result['rows'][-1]['industryUp'] > result['rows'][-1]['marketUp']
    for r in live:
        r['labels'] = {}
    assert study(data, decision, live, 20)['environment'] == result
    for r in data['2026-09-08', '14:30']:
        r['labels'][DIRECTION] = (decision.isoformat(), 1)
    assert 'environment' not in study(data, decision, live, 20)


def test_three_books_keep_original_picks_on_missing_prices_and_reject_swapped_ids():
    data, rows, decision = sample()
    context = study(data, decision, rows, 20)['environment']
    day, cutoff = str(decision.date()), '14:30'
    entry = {'day': day, 'cutoff': cutoff, 'pairs': [], 'study': {'environment': context}}
    plans = defaultdict(dict)
    for name in ('ranking', 'peerRanking'):
        swapped = deepcopy(context)
        swapped[name].reverse()
        environment_comparison(entry, swapped, rows, plans)
        assert not plans
    wrong_id = deepcopy(context)
    wrong_id['rows'][0]['reportId'] = 'wrong'
    environment_comparison(entry, wrong_id, rows, plans)
    assert not plans
    rows[0]['labels'].pop('10:00')
    environment_comparison(entry, context, rows, plans)
    assert plans[cutoff, 'envBase'][day] == ['0', '1', '2']
    assert plans[cutoff, 'envPool'][day] == [r['code'] for r in context['ranking'][:3]]
    assert len(plans) == 3
    summary = environment_summary([entry])[cutoff]
    assert summary['calibrated']['count'] == 10 and summary['groups'][1]['paired'] == 0
    assert all(r['relativeNetDays'] == 0 and r['relativeNet'] is None for r in summary['lanes'])


def test_holdings_stay_direction_only_and_frozen_studies_require_timely_evidence():
    data, rows, decision = sample('15:00')
    context = study(data, decision, rows[:1], 20)['environment']
    assert 'ranking' not in context and not context['rankFit']
    assert context['rows'][0]['calibrated'] == context['rows'][0]['industryUp']
    key = '2026-09-10', '15:00'
    for change in ({'costBps': 30}, {'version': 'old'}, {'rows': [{}]},
                   {'market': {**context['market'], 'receivedAt': '2026-09-10T15:00:01'}},
                   {'directionFit': {**context['directionFit'], 'through': decision.isoformat()}}):
        assert not environment.valid({**context, **change}, key, 20)
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_automation_job(key PRIMARY KEY, payload)')
    for i in range(3):
        slot = f'2026-09-10T15:1{i}:00'
        value = {'origin': 'FORWARD', 'asOf': decision.isoformat(), 'version': VERSION, 'costBps': 20,
                 'computedAt': slot if i != 2 else '2026-09-10T18:00:00',
                 'environment': study(data, decision, rows[i:i+1], 20)['environment']}
        job = {'signalDate': key[0], 'mode': 'AFTER_CLOSE_HOLDING', 'phase': 'PREDICT', 'cutoff': '15:00',
               'shadowStudy': value, 'startedAt': slot, 'finishedAt': slot}
        db.execute('INSERT INTO overnight_automation_job VALUES(?,?)', (key[0] + str(i), json.dumps(job)))
    saved = frozen(db, datetime(2026, 9, 11))[key]
    db.close()
    assert len(saved['environment']['rows']) == 2
    entry = {'day': key[0], 'cutoff': key[1], 'study': saved}
    plans = defaultdict(dict)
    environment_comparison(entry, saved['environment'], rows[:2], plans)
    result = environment_summary([entry])['15:00']
    assert not plans and not result['groups'] and not result['lanes']


def test_broken_industry_snapshot_does_not_disable_other_studies():
    data, rows, decision = sample()
    day, received = str(decision.date()), '2026-09-10T14:22:00'
    quote = {'observedAt': received, 'receivedAt': received, 'return': .01, 'drawdown': -.02}
    market = {'quality': 'SUFFICIENT', 'expectedSymbols': 1000, 'protocol': staged_forecast.PROTOCOL,
              'quotes': {str(i): quote for i in range(1000)}, 'observedAt': received, 'receivedAt': received}
    payload = {'market': market, 'receivedAt': received, 'signalDate': day, 'cutoff': '14:30', 'memberships': [{}]}
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE overnight_context_snapshot(signal_date, cutoff, received_at, payload)')
    db.execute('INSERT INTO overnight_context_snapshot VALUES(?,?,?,?)', (day, '14:30', received, json.dumps(payload)))
    staged_forecast.market_inputs(db, day, '14:30', rows)
    db.close()
    result = study(data, decision, rows, 20)
    assert result['environmentError'] == 'KeyError' and 'environment' not in result
    assert result['staged']['marketCount'] == len(rows)
