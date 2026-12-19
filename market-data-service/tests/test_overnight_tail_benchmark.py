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


def test_comparing_forecast_sources_fixes_both_membership_and_all_settlement_requirements():
    live = [{'reportId': str(i), 'code': str(i), 'forecasts': {
        '10:00': {'JOINT': float(i), 'DAILY_MINUTE': 6. - i}}} for i in range(8)]
    live[6]['forecasts']['10:00'].pop('JOINT')
    live[7]['forecasts']['10:00']['DAILY_MINUTE'] = float('inf')
    selected = [{'reportId': str(i), 'code': str(i), 'rank': i + 1} for i in range(8)]
    sources = review.common_sources(live, selected)
    assert sources['cohort'] == list('012345')
    assert not review.common_sources(live[1:], selected)
    records = [{'code': str(i), 'actual': .02 if i <= 2 else -.03} for i in range(6)]
    first = {'day': '2026-12-14', 'records': records, 'commonSources': sources}
    second = {**first, 'day': '2026-12-15', 'records': records[:-1]}
    assert not review.summarize([first])['dates']
    result = review.summarize([first, second], 'commonSources')
    assert result['dates'] == ['2026-12-14'] and result['windows'] == 2 and result['samples'] == 6
    methods = {m['method']: m['profit'] for m in result['methods']}
    assert methods == {'pool': .5, 'JOINT': 0., 'DAILY_MINUTE': 1., 'selected': 1.}
    selected[0]['reportId'] = 'other'
    assert review.common_sources(live, selected)['signals']['selected'] is None


def test_staged_comparator_requires_both_fits_and_market_inputs_before_decision():
    cohort = {'a': 'a', 'b': 'b'}
    fit = {'through': '2026-09-10T13:15', 'fingerprint': 'known'}
    rows = [{'reportId': c, 'code': c, 'expected': i / 100} for i, c in enumerate(cohort)]
    info = {'version': review.staged_forecast.VERSION, 'marketThrough': '2026-09-10T14:20',
            'targets': {'OPEN': fit, '10:00': {**fit, 'rows': rows}}}
    assert review.staged_signal(info, cohort, NOW) == {'a': 0., 'b': .01}
    for target in ('OPEN', '10:00'):
        for update in [{'through': NOW.isoformat()}, {'through': 'bad'}, {'through': None}, {'fingerprint': ''}]:
            targets = {**info['targets'], target: {**info['targets'][target], **update}}
            assert review.staged_signal({**info, 'targets': targets}, cohort, NOW) is None
    assert review.staged_signal({**info, 'marketThrough': '2026-09-10T14:31'}, cohort, NOW) is None
    assert review.staged_signal('broken', cohort, NOW) is None


def comparison_day(day, codes, hits, signals):
    return {'day': day, 'records': [{'code': c, 'actual': .01 if c in hits else 0.} for c in codes],
            'benchmark': {'cohort': codes, 'signals': signals}}


def test_best_of_many_counts_identical_and_overlapping_lists_only_once_per_shuffle():
    codes = list('abcdef')
    up = dict(zip(codes, range(6)))
    down = dict(zip(codes, reversed(range(6))))
    signals = {'a': up, 'b': up, 'unavailable': None}
    window = comparison_day('2026-12-16', codes, 'def', signals)
    same = review.summarize([window])['bestOfMany']
    assert same == {'methods': 2, 'distinct': 1, 'draws': 20, 'atLeast': 1, 'exact': True,
                    'observed': 1., 'seed': None}
    signals['other'] = down
    opposite = review.summarize([window])['bestOfMany']
    assert opposite == {**same, 'methods': 3, 'distinct': 2, 'atLeast': 2}
    signals['other'] = None
    signals['b'] = None
    assert 'bestOfMany' not in review.summarize([window])


def test_shared_permutations_preserve_daily_profit_counts_and_boundary_weights():
    codes = list('abcdef')
    a = dict(zip(codes, [4, 3, 2, 2, 1, 0]))
    b = dict(zip(codes, [0, 1, 2, 3, 4, 5]))
    signals = {'first': a, 'second': b}
    days = [comparison_day('2026-12-14', codes, 'abc', signals),
            comparison_day('2026-12-15', codes, 'bef', signals)]
    skipped = comparison_day('2026-12-16', codes, 'abc', signals)
    skipped['records'][5]['actual'] = None
    report = review.summarize([*days, skipped])['bestOfMany']
    # Units of 1/6. The first list shares its last slot evenly between c and d.
    choices = []
    for hits in combinations(codes, 3):
        choices.append((2 * len(set('ab') & set(hits)) + len(set('cd') & set(hits)),
                        2 * len(set('def') & set(hits))))
    assert report['observed'] == pytest.approx(7 / 12)
    assert report['exact'] and report['draws'] == 400
    assert report['atLeast'] == sum(max(x + z, y + w) >= 7 for (x, y), (z, w) in product(choices, repeat=2))
    single = [comparison_day('2026-12-17', codes, [], signals)]
    assert review.summarize(single)['bestOfMany']['atLeast'] == 1


def test_large_label_space_is_reproducible_and_matches_the_known_disjoint_top_three_rate():
    from math import comb

    codes = [str(i) for i in range(18)]
    signals = {'high': dict(zip(codes, range(18))), 'low': dict(zip(codes, reversed(range(18))))}
    day = comparison_day('2026-12-18', codes, codes[:9], signals)
    observed = review.summarize([day])['bestOfMany']
    assert not observed['exact'] and observed['draws'] == review.PERMUTATIONS
    assert observed['atLeast'] / observed['draws'] == pytest.approx(2 * comb(15, 6) / comb(18, 9), abs=.015)
    day['benchmark']['cohort'].reverse()
    assert observed == review.summarize([day])['bestOfMany']
