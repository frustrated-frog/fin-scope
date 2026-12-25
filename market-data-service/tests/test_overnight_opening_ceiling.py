import pytest

from finscope_market_data.overnight import opening_ceiling as ceiling
from finscope_market_data.overnight import opening_direction as direction
from finscope_market_data.overnight import opening_review, opening_update
from finscope_market_data.overnight.models import MinuteBar


def opening(close=11.68, high=11.68, low=10.56):
    return MinuteBar(ended_at='2026-12-25T09:35', open=10.56, high=high, low=low, close=close, amount=1.e7)


def test_integer_cents_only_supported_boards_and_no_rounding_of_adjusted_prices():
    assert ceiling.band('600001.SH', 10.05) == [905, 1106]
    assert ceiling.band('000795.SZ', 10.62) == [956, 1168]
    assert ceiling.band('301001.SZ', 10.62) == [850, 1274]
    for code in ('000001.SH', '600001.SZ', '688001.SH', '300123.SH', '510300.SH', 'other'):
        assert ceiling.band(code, 10.) is None
    for value in (True, None, 0, 10.123, float('nan')):
        assert ceiling.band('000795.SZ', value) is None


def test_only_exact_untouched_upper_close_shrinks_never_promotes_a_lower_bounce():
    limits = ceiling.band('000795.SZ', 10.62)
    assert ceiling.predict(limits, opening(), .6) == .3
    assert ceiling.predict(limits, opening(), .4) == .2
    assert ceiling.predict(None, opening(), .6) == .6
    for bar in (opening(close=11.67), opening(high=11.69), opening(low=9.55), opening(low=10.541),
                opening(close=9.56, low=9.56), opening().model_copy(update={'amount': 0.})):
        assert ceiling.predict(limits, bar, .6) == .6


def test_eligibility_uses_both_original_lists_and_requires_stock_history_and_prior_prices():
    codes = [f'00000{i}.SZ' for i in range(1, 7)]
    groups = {'14:30': {'rows': [{'code': c, 'name': '普通'} for c in codes]},
              '14:45': {'rows': [{'code': c, 'name': name}
                                 for c, name in zip(codes, ('普通', 'XD股票', '*ST股票', 'N股票'))]}}
    activity = {'references': dict.fromkeys(codes[:-1])}
    gap = {'references': dict.fromkeys(codes[:-2], [10., 10.62]) | {codes[-1]: [10., 10.62]},
           'referenceId': 'id', 'session': '2026-12-24'}
    assert ceiling.freeze(groups, activity, gap)['references'] == {codes[0]: [956, 1168]}
    assert ceiling.freeze(groups, {'references': {}}, gap) is None
    assert ceiling.freeze(groups, activity, None) is None


def test_ceiling_needs_paired_gains_over_both_forecasts_and_no_lost_rises():
    rows = []
    for day in range(8):
        for i in range(6):
            p = {direction.BASE: .49, opening_update.BLEND: .65 if i == 0 else .55 if i >= 3 else .45}
            p[ceiling.FIELD] = p[opening_update.BLEND] / 2 if i == 0 else p[opening_update.BLEND]
            rows.append((f'2026-12-{day+1:02d}', str(i), .01 if i >= 3 else 0., p))

    def choose(slots=('14:30', '14:45')):
        return direction.select(rows, '2026-12-25', fields=(direction.BASE, opening_update.BLEND, ceiling.FIELD),
                                by_cutoff={s: rows for s in slots})

    assert choose(('14:30',))['field'] == direction.BASE
    assert choose()['field'] == ceiling.FIELD
    assert choose()['scores'][ceiling.FIELD]['withoutBestVsBlend'] == 7
    d, c, _, p = rows[0]
    rows[0] = d, c, .02, p
    assert choose()['field'] != ceiling.FIELD
    del p[ceiling.FIELD]
    assert ceiling.FIELD not in choose()['scores']


def test_review_counts_actual_prevented_false_alarms_and_keeps_fallbacks():
    rows = [{'code': 'a', 'status': 'SETTLED', 'actualMove': 0., 'verified': True, 'ceilingBlendFallback': False,
             direction.ACTIVITY: .47, opening_update.BLEND: .55, ceiling.FIELD: .275},
            {'code': 'b', 'status': 'SETTLED', 'actualMove': .02, 'verified': True, 'ceilingBlendFallback': True,
             direction.ACTIVITY: .47, opening_update.BLEND: .55, ceiling.FIELD: .55}]
    result = opening_review.paired_accuracy([{'rows': rows}], ceiling.FIELD)
    assert result['samples'] == 2 and result['fallbacks'] == result['blockedFalseAlarms'] == 1
    assert result['lostHits'] == 0 and result['ceilingBlend']['correct'] == 2
    assert result['ceilingBlend']['brier'] == pytest.approx((.275 ** 2 + .45 ** 2) / 2)
