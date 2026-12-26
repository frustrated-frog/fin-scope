from types import SimpleNamespace

import pytest

from finscope_market_data.overnight import morning_market_shift as shift


def issued(values, cut='14:45'):
    return [dict(code=str(i), cutoff=cut, base=p) for i, p in enumerate(values)]


def test_breadth_counts_active_stocks_once_and_keeps_flats():
    def quote(i, price, name='样本', volume=100):
        symbol = SimpleNamespace(market=SimpleNamespace(value='SH'), code=f'600{i:03}')
        return SimpleNamespace(symbol=symbol, name=name, is_a_share=True, previous_close=10., open=10.,
                               volume=volume, close=price)

    sample = [quote(i, 11 if i < 5 else 10) for i in range(20)]
    excluded = [quote(22, 12, name='*ST样本'), quote(23, 12, name='退市'), quote(24, 11, volume=0)]
    assert shift.breadth(sample[:-1] + excluded) is None
    assert shift.breadth(sample + excluded) == .25
    with pytest.raises(ValueError, match='Duplicate'):
        shift.breadth(sample + sample[:1])


def test_scanned_turnover_excludes_inactive_names_but_keeps_rejected_stocks():
    rows = [dict(instrumentCode=str(i), amount=i, selected=i > 18) for i in range(21)]
    assert shift.turnover(rows) == 10.5
    assert shift.turnover(rows[:-1]) is None
    with pytest.raises(ValueError, match='observation'):
        shift.turnover(rows + rows[-1:])
    assert shift.activity([1, 2, 3, 3, 4], 3) == .6
    assert shift.activity([1, 2, 3, 4], 10) is None
    assert shift.activity([1, 2, None, 4, 5], 10) is None
    assert shift.activity([1, 2, 3, 4, 5], None) is None


def test_market_shift_uses_all_issues_before_merging_and_preserves_flat_probabilities():
    first = issued([.47] * 3 + [.53] * 3, '14:30')
    last = issued([.50] * 3)
    trial, difference, status = shift.decide(last + first, 1., {'14:30': 1., '14:45': 1.}, 0)
    assert [trial[str(i)] for i in range(3)] == [.5] * 3
    assert [trial[str(i)] for i in range(3, 6)] == pytest.approx([.525] * 3)
    assert difference == 0 and status == 'APPLIED'
    trial, difference, _ = shift.decide(first, 1., {'14:30': 1.}, 0)
    assert trial['0'] == pytest.approx(.505)
    assert difference == 3
    neutral = issued([.5] * 8)
    assert set(shift.decide(neutral, 1., {'14:45': 1.}, 0)[0].values()) == {.5}


@pytest.mark.parametrize('market,prior,expected', [(1., 15, 18), (0., -15, -18)])
def test_call_difference_is_bounded_without_rewriting_individual_scores(market, prior, expected):
    rows = issued([.47] * 3 + [.53] * 3)
    historical = {r['code']: r['base'] for r in rows}
    _, count, status = shift.decide(rows, market, {'14:45': market}, prior)
    assert count == expected and status == 'APPLIED'
    assert shift.decide(rows, market, {'14:45': market}, count) == (historical, count, 'COUNT_LIMIT')
    assert shift.decide(rows, None, {'14:45': market}, count) == (historical, count, 'MISSING_CONTEXT')
    assert shift.decide(rows, market, {}, count) == (historical, count, 'MISSING_CONTEXT')


def test_reject_bad_issues_and_invalid_previous_state():
    rows = issued([.5, .55])
    with pytest.raises(ValueError, match='forecast'):
        shift.decide(rows + rows, .5, {'14:45': .5}, 0)
    with pytest.raises(ValueError, match='difference'):
        shift.decide(rows, .5, {'14:45': .5}, 19)
    with pytest.raises(ValueError, match='forecast'):
        shift.decide(issued([float('nan')]), None, {}, 0)
    with pytest.raises(ValueError, match='fraction'):
        shift.decide(rows, .5, {'14:45': 1.1}, 0)
