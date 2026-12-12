from datetime import datetime
import json
import os

from finscope_market_data.overnight import pool_expansion as pool
from finscope_market_data.overnight.source_comparison import compose


def test_lanes_deduplicate_and_require_actual_industry_peers():
    members = {str(i): {'relative_momentum_20': .05, 'volatility_20': .01 + i / 1000,
                        'momentum_5': i / 100, 'return_1': -.01, 'amount_ratio_20': .8} for i in range(7)}
    members['5'].update(momentum_5=-.03, return_1=.01)
    members['6'].update(newHigh=True, amount_ratio_20=1.8, return_1=.02)
    lanes = pool.lane_order(members, {'1': 'A', '2': 'A', '3': 'A', '4': 'B'})
    assert lanes['INDUSTRY'] == ['3']
    assert lanes['BREAKOUT'] == ['6']
    assert lanes['REVERSAL'] == ['5']
    assert '5' not in lanes['PULLBACK']
    order = list(pool.interleave(lanes))
    assert len(set(c for c, _ in order)) == len(order) == 7


def test_daily_universe_never_loads_late_or_nonconsecutive_packages(tmp_path, monkeypatch):
    now = datetime(2026, 12, 10, 14, 20)
    day = now.date()
    for i in range(20):
        day = pool.previous_session(day)
        path = tmp_path / f'{day:%Y%m%d}.zip'
        path.touch()
        os.utime(path, (1, 1))
    monkeypatch.setattr(pool, '_package', lambda *_: {'SH:600001': (1.01, 10, 2e8), 'SH:688001': (1.03, 10, 2e8)})
    result = pool.diversified_pool(tmp_path, [tmp_path], now)
    assert list(result) == ['600001'] and result['600001']['universeSource'] == 'TDX'
    os.utime(path, (2e9, 2e9))
    assert not pool.diversified_pool(tmp_path, [tmp_path], now)
    report = {'as_of_date': '2026-12-09', 'retrieved_at': '2026-12-10T14:21', 'candidates': [
        {'code': '600002', 'factors': {'relative_momentum_20': .1, 'volatility_20': .02}}]}
    (tmp_path / '2026-12-09.json').write_text(json.dumps(report))
    assert not pool.diversified_pool(tmp_path, [tmp_path], now)
    assert pool.diversified_pool(tmp_path, [], now.replace(minute=22))['600002']['universeSource'] == 'DISCOVERY'


def test_equal_budget_rebalances_surviving_lanes_after_live_quote_checks():
    base = [{'instrumentCode': str(i)} for i in range(6)]
    candidates = {c: {'lane': lane, 'poolDay': '2026-12-09'} for c, lane in zip('ABCD', 'XXXY')}
    live = [{'instrumentCode': c, 'instrumentName': c, 'broadEligible': True, 'quoteAt': '14:21'} for c in candidates]
    result = compose({'candidates': base}, candidates, live + [{**live[0], 'quoteAt': '14:22', 'broadEligible': False}])
    assert result['expanded'] == ['0', '1', '2', '3', 'B', 'D']
    assert len(result['base']) == len(result['expanded'])
