from itertools import combinations, product
import json

import numpy as np
import pytest

from finscope_market_data.overnight import quant_factors, tail_benchmark as review
from finscope_market_data.overnight.v2_ranking import study
from test_overnight_selection import NOW, sample


def test_without_replacement_range_matches_all_possible_equal_weight_portfolios():
    populations = [(6, 3), (7, 1), (8, 6)]
    counts = [[sum(i < pos for i in codes) for codes in combinations(range(total), 3)]
              for total, pos in populations]
    rates = [sum(picks) / 9 for picks in product(*counts)]
    low, high = np.quantile(rates, [.05, .95], method='inverted_cdf')
    assert review.random_range(populations) == {'low': low, 'high': high}
    assert review.random_range([(6, 0), (6, 6)]) == {'low': .5, 'high': .5}
    assert review.random_range([(6, 3)])['low'] == 0.
    assert review.random_range([(18, 9)] * 60)['low'] > .4


def test_missing_mismatched_and_flat_scores_do_not_become_selectors():
    cohort = {'a': '1', 'b': '2'}
    rows = [{'code': 'a', 'reportId': '1', 'score': -.001}, {'code': 'b', 'reportId': '2', 'score': 0.}]
    assert review.signal(rows, 'score', cohort) == {'a': -.001, 'b': 0.}
    assert not review.signal(rows[:1], 'score', cohort)
    assert not review.signal(rows * 2, 'score', cohort)
    for change in [{'score': 1.e-12}, {'score': float('nan')}, {'score': None}, {'score': True},
                   {'fallback': True}, {'reportId': 'another'}]:
        assert review.signal([{**rows[0], **change}, rows[1]], 'score', cohort) is None


def test_all_methods_share_the_same_whole_cohort_days_and_tied_weight():
    cohort = list('abcdef')
    signals = {'original': dict(zip(cohort, [4, 3, 2, 2, 1, 0])),
               'selected': dict(zip(cohort, range(6)))}
    outcomes = [.01, 0., -.02, .06, -.01, -.03]
    records = [{'code': c, 'actual': y} for c, y in zip(cohort, outcomes)]
    first = {'day': '2026-12-14', 'records': records, 'benchmark': {'cohort': cohort, 'signals': signals}}
    second = {'day': '2026-12-15', 'records': records[:-1], 'benchmark': first['benchmark']}
    third = {'day': '2026-12-16', 'records': records, 'benchmark': {
        'cohort': cohort, 'signals': {**signals, 'selected': None}}}
    result = review.summarize([first, second, third])
    assert result['dates'] == [first['day'], third['day']] and result['windows'] == 3
    assert result['samples'] == 12 and result['unavailable'] == [{'method': 'selected', 'available': 1}]
    pool, original = result['methods']
    assert pool['profit'] == pytest.approx(1 / 3) and pool['ic'] is None
    assert original['tied'] == 2
    assert original['net'] == pytest.approx(.01)
    assert original['loss'] == pytest.approx(1 / 6)
    assert original['profit'] == pytest.approx(.5)
    assert original['icDays'] == 2
    assert not review.summarize([second])['methods']
    assert json.dumps(result, allow_nan=False)


def test_negative_rank_direction_and_exclusion_of_prior_only_forecasts():
    data, live = sample()
    snapshot = study(data, NOW, live, 20)
    before = [{**r, 'expected': i / 100} for i, r in enumerate(live)]
    result = review.inputs(snapshot, before, live)
    assert result['signals']['direction'] is None
    top = snapshot['selection']['rows'][0]
    assert result['signals']['selected'][top['code']] == -1
    assert result['signals']['original'][live[-1]['code']] == .09
    assert not review.inputs(snapshot, before[:5], live)


def test_factor_overlay_requires_timely_snapshot_and_original_identifiers():
    def run(stamp, origin='FORWARD'):
        original = [{'code': 'a', 'reportId': '1'}, {'code': 'b', 'reportId': '2'}]
        factors = {'version': quant_factors.VERSION, 'origin': origin, 'poolDay': '2026-09-09',
                   'expectedPoolDay': '2026-09-09', 'availableAt': stamp, 'poolFingerprint': 'frozen',
                   'rows': [{**original[0], 'score': .5, 'probability': .46, 'factorScore': .2},
                            {**original[1], 'score': .5, 'probability': .45, 'factorScore': None}]}
        review.add_factors({'quantFactors': factors, 'cutoff': '14:30', 'signalDate': '2026-09-10'}, original)
        return original
    assert [r['factorRank'] for r in run('2026-09-10T06:29:59+00:00')] == [1, 2]
    for stamp in ('2026-09-10T06:30:00+00:00', '2026-09-09T15:22', 'bad'):
        assert 'factorRank' not in run(stamp)[0]
    assert 'factorRank' not in run('2026-09-10T06:29:59+00:00', 'REPLAY')[0]
