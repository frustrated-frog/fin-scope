from datetime import datetime

import pytest

from finscope_market_data.overnight import distribution_timing as timing
from finscope_market_data.overnight.distribution_review import ARMS, paired
from finscope_market_data.overnight.models import MinuteBar
from test_overnight_automation import flow

DAY = '2026-09-10'
END = datetime.fromisoformat(DAY + 'T14:55')
FIRST = {'code': 'A', 'actual': .098, 'proxyEntry': 10.}


def minute(price):
    return MinuteBar(ended_at=END, open=price, high=price + .1, low=price - .1, close=price, amount=100.)


def test_fixed_list_preserves_frozen_entry_over_revised_bar_and_checks_exit(flow):
    store = flow[0].service.store
    store.save_bars('A', [minute(11.01)])
    late = {'code': 'A', 'actual': -.002, 'proxyEntry': 11.}
    with store.connect() as db:
        result = timing.delayed_net(db, DAY, 'A', FIRST, late, 20, END)
        assert result == {'status': 'FROZEN', 'revised': True, 'net': -.002, 'entry': 11.}
        conflict = timing.delayed_net(db, DAY, 'A', FIRST, {**late, 'actual': .12}, 20, END)
        assert conflict == {'status': 'INCONSISTENT_EXIT'}
        assert timing.delayed_net(db, DAY, 'A', FIRST, None, 20, END.replace(minute=54)) == {'status': 'UNSETTLED'}
        assert timing.delayed_net(db, DAY, 'B', FIRST, None, 20, END) == {'status': 'NO_BAR'}
        delayed = timing.delayed_net(db, DAY, 'A', FIRST, None, 20, END)
        assert delayed['net'] == pytest.approx(11 / 11.01 - 1 - .002)


def window(record):
    code = record['code']
    outcomes = {} if record['actual'] is None else {code: record['actual']}
    return {'records': [record], 'pairs': {'1': paired({k: [code] for k in ARMS}, outcomes, 1)}}


def test_disjoint_lists_keep_fee_day_and_horizon_separate_and_split_adds_up(flow):
    store = flow[0].service.store
    store.save_bars('A', [minute(11)])
    first = window(FIRST)
    second = window({'code': 'B', 'actual': .03, 'proxyEntry': 18.})
    series = {('14:30', 20, 'OPEN'): [(DAY, first)],
              ('14:45', 10, 'OPEN'): [(DAY, second)], ('14:45', 20, 'CLOSE'): [(DAY, second)]}
    with store.connect() as db:
        assert timing.compare(db, series, END, ARMS, [1]) == []
        series['14:45', 20, 'OPEN'] = [('2026-09-09', second)]
        assert timing.compare(db, series, END, ARMS, [1])[0]['ranks'][0]['windows'] == 0
        series['14:45', 20, 'OPEN'] = [(DAY, second)]
        rank = timing.compare(db, series, END, ARMS, [1])[0]['ranks'][0]
    assert rank['paired'] == rank['splitDays'] == 1
    arm = rank['score']
    assert arm['wins'] == arm['overlap'] == 0 and arm['withoutBest'] is None
    split = arm['split']
    assert split['delayed'] == pytest.approx(-.002) and split['fromBars'] == 1
    assert split['delayed'] - split['early'] == pytest.approx(-.1)
    assert split['late'] - split['delayed'] == pytest.approx(.032)
    assert second['delayedEarlyList']['A']['status'] == 'BAR'


def test_missing_delayed_bar_excludes_all_arms_only_from_split():
    order = {'direction': ['A'], 'expected': ['A'], 'score': ['B']}
    first = paired(order, {'A': .1, 'B': .2}, 1)
    second = paired(order, {'A': .2, 'B': .1}, 1)
    missing = paired(order, {'A': .1}, 1)
    prices = {'A': {'net': .2, 'status': 'BAR'}, 'B': {'status': 'NO_BAR'}}
    rows = [timing.contrast(first, later, ARMS, prices) for later in [second, missing, None]]
    summary = timing.aggregate(list(enumerate(rows)), 1, ARMS)
    assert summary['windows'] == 2 and summary['paired'] == 1 and summary['splitDays'] == 0
    assert 'split' not in summary['direction'] and 'split' not in summary['score']
    assert summary['score']['overlap'] == 1 and summary['direction']['wins'] == 1
