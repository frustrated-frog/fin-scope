from copy import deepcopy

import pytest

from finscope_market_data.overnight import opening_flat_history as history
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest

DAY = '2026-12-25'
BAR = MinuteBar(ended_at=f'{DAY}T09:35', open=10., high=10.02, low=10., close=10.02, amount=1.e6)


def test_flags_keep_calendar_holes_and_exclude_today_future_and_older_sessions():
    dates = history.sessions(DAY)
    assert len(dates) == 20 and dates[0] == '2026-12-24'
    observations = [(d, 'A', 0.) for d in (DAY, '2026-12-26', '2026-12-19', '2026-10-12')]
    observations.extend([(dates[-1], 'A', 0.), (dates[0], 'A', -.01), (dates[1], 'A', None)])
    model = history.freeze(DAY, ['A', 'B'], observations, 'id')
    assert model['references'] == {'A': 'M' + '-' * 18 + 'F', 'B': '-' * 20}
    assert history.valid(model, DAY, ['B', 'A'], 'id')
    assert not history.valid(model, DAY, ['A'], 'id')
    assert not history.valid(model, DAY, ['A', 'B'], 'wrong')
    assert not history.valid(model, '2026-12-28', ['A', 'B'], 'id')
    changed = deepcopy(model)
    changed['references']['A'] = 'F' * 20
    assert not history.valid(changed, DAY, ['A', 'B'], 'id')
    for invalid in ['F' * 19, 'U' * 20, None]:
        changed['references']['A'] = invalid
        changed['referenceId'] = digest(changed['references'])
        assert not history.valid(changed, DAY, ['A', 'B'], 'id')
    with pytest.raises(ValueError, match='duplicate'):
        history.freeze(DAY, ['A'], observations + [(dates[0], 'A', 0.)], 'id')


def test_only_excess_ties_can_reduce_the_previous_probability():
    row = history.evaluate('FF' + 'M' * 8 + '-' * 10, BAR, None, .05, .52)
    expected = .52 * (1 - .5 * (.2 - .05) * (1 - .8 ** 10))
    assert row == {history.FIELD: pytest.approx(expected), 'flatHistorySamples': 10,
                   'flatHistoryFlats': 2, 'flatHistoryFallback': False}
    assert row[history.FIELD] < .5
    assert history.evaluate('F' + 'M' * 19, BAR, None, .05, .52)[history.FIELD] == .52
    assert history.evaluate('M' * 20, BAR, None, .1, .52)[history.FIELD] == .52
    assert history.evaluate('F' * 20, BAR, None, 0., .52)[history.FIELD] == .26


@pytest.mark.parametrize('flags,bar,limits,prior,reason', [
    ('F' * 9 + '-' * 11, BAR, None, .01, 'SHORT_HISTORY'),
    ('F' * 20, BAR, [980, 1002], .01, 'CEILING'),
    ('F' * 20, BAR.model_copy(update={'low': 9.999}), None, .01, 'OFF_GRID'),
    ('F' * 20, BAR, None, None, 'NO_CALIBRATION'),
])
def test_unusable_history_remains_a_paired_fallback(flags, bar, limits, prior, reason):
    row = history.evaluate(flags, bar, limits, prior, .49)
    assert row[history.FIELD] == .49
    assert row['flatHistoryFallback'] and row['flatHistoryReason'] == reason
