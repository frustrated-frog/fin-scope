import json
from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.overnight import morning_intraday_rank as rank
from finscope_market_data.overnight import morning_intraday_replay as replay, morning_intraday_review as review
from finscope_market_data.overnight import morning_scan_panel as dataset, morning_scan_replay as scan
from test_overnight_morning_scan import CODES, DATES, cli, synthetic
from test_overnight_opening_scan import bar


def test_signal_mornings_do_not_need_an_entry_or_six_days_of_history():
    panel = dataset.Panel(DATES[:3], CODES)
    day = DATES[0]
    bars = {'09:35': bar(day, '09:35', 10.1), '10:00': bar(day, '10:00', 10.2)}
    panel.observe(0, {CODES[0]: bars}, [])
    assert panel.mornings[0, 0] == pytest.approx(.02)
    assert np.isnan(panel.prices).all()
    bars['10:00'] = bar(day, '10:00', 10.2, amount=0)
    assert dataset.opening_move(bars) is None


def example():
    panel = synthetic(163)
    panel.mornings[101:161] = -np.arange(len(CODES)) * .001
    panel.x['14:45'][160, :, rank.INTRADAY] = -np.arange(len(CODES)) * .002
    panel.x['14:45'][160, :, rank.OVERNIGHT] = 0.
    panel.mornings[101:132, 4] = np.nan
    issued = [dict(code=c, cutoff='14:45', base=.4 + i / 100, trial=.49) for i, c in enumerate(CODES)]
    latest = [dict(row, price=(i < 10), trade=None) for i, row in enumerate(issued)]
    latest[5]['price'] = None
    earlier = {**issued[0], 'cutoff': '14:30', 'base': .99}
    return panel, dict(day=DATES[160], targetDay=DATES[161], issued=[earlier, *issued], latest=latest)


def test_intraday_ranking_cannot_read_targets_later_sessions_or_expired_history():
    panel, entry = example()
    initial, versions = replay._day(panel, 160, [entry])
    assert initial['profiles'][CODES[4]] is None
    assert initial['profiles'][CODES[5]] == pytest.approx([-.01, -.005])
    assigned = initial['probabilities'][0]
    original = {r['code']: r['base'] for r in entry['latest']}
    assert assigned[CODES[0]] == .4
    assert assigned[CODES[4]] == original[CODES[4]]
    assert assigned[CODES[5]] > .5 and versions[0][5]['price'] is None
    assert {k for k, p in original.items() if p > .5} != {k for k, p in assigned.items() if p > .5}
    assert sorted(assigned.values()) == sorted(original.values())
    panel.mornings[:101] = panel.mornings[161:] = 100
    panel.prices[:] = 100
    for values in panel.moves.values():
        values[:] = 100
    for row in entry['latest']:
        row.update(price=True, trade=True)
    assert replay._day(panel, 160, [entry])[0] == initial


@pytest.mark.parametrize('field, value', [('cutoff', '14:30'), ('base', .45), ('trial', .41), ('price', 1)])
def test_discard_conflicting_forecast_or_non_binary_outcome(field, value):
    panel, entry = example()
    entry['latest'][0][field] = value
    with pytest.raises(ValueError, match='morning'):
        replay._day(panel, 160, [entry])


def test_reject_different_days_or_labels_across_offsets_even_when_totals_match():
    panel, entry = example()
    other = deepcopy(entry)
    other['latest'][0]['price'] = False
    other['latest'][-1]['price'] = True
    with pytest.raises(ValueError, match='outcomes'):
        replay._day(panel, 160, [entry, other])
    with pytest.raises(ValueError, match='issues'):
        replay._day(panel, 160, [{**entry, 'day': DATES[159]}])


def test_unknown_outcomes_occupy_places_and_do_not_improve_brier_or_accuracy():
    rows = [dict(base=.5, rank=.6, price=True), dict(base=.6, rank=.5, price=False),
            dict(base=.4, rank=.7, price=None), dict(base=.7, rank=.4, price=None)]
    scores = review.daily(rows, 'price', 'base', 'rank')
    missing = review.daily(rows[2:], 'price', 'base', 'rank')
    single = review.daily(rows[:1], 'price', 'base', 'rank')
    assert (scores['gain'], scores['worst'], scores['hitGain'], scores['falseCallGain']) == (2, 0, 1, -1)
    assert (scores['minHitGain'], scores['maxHitGain'], scores['maxFalseCallGain']) == (0, 2, 0)
    assert review.summarize([[missing]]) is None
    s = review.summarize([[scores], [missing], [single]])
    assert s['samples'] == 3
    assert s['days'] == 2
    assert s['primary']['gainWithoutBest'] == 1
    assert s['primary']['worst'] == -1
    assert s['primary']['gainBlockInterval95'] is None
    assert s['primary']['baseBrier'] == pytest.approx(((.25 + .36) / 2 + .25) / 2)


def test_same_dates_and_opposite_offsets_do_not_multiply_evidence():
    rows = [dict(base=.49, rank=.51, price=True)]
    win = review.daily(rows, 'price', 'base', 'rank')
    loss = review.daily(rows, 'price', 'rank', 'base')
    result = review.summarize([[win, loss] for _ in range(20)])
    assert result['samples'] == 20 and result['gains'] == [20, -20]
    assert result['primary']['gainBlockInterval95'] == [1., 1.]
    assert result['mean']['gainBlockInterval95'] == [0., 0.]
    with pytest.raises(ValueError, match='coverage'):
        review.summarize([[win, loss], [loss]])


def test_standalone_replay_leaves_parent_report_untouched_and_explains_empty_lists():
    panel = synthetic(164)
    panel.mornings[:] = .001
    report = scan.compare(panel)
    original = deepcopy(report)
    result = replay.compare(panel, report)
    assert report == original
    assert result['price']['summary']['price']['pool']['gains'] == report['summary']['price']['price']['gains']
    assert result['volume']['summary']['trade']['rank'] is None
    assert result['resamples'] == 10_000 and not result['eligible'] and not result['prospective']
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert '未结算换入' in '\n'.join(cli.intraday_lines(result['price']['summary']['price']))
