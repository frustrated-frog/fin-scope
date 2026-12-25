from copy import deepcopy

import pytest

from finscope_market_data.overnight import opening_resolution as resolution
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest


def fit(pattern):
    observations, sample = [], []
    for d in range(20):
        day = f'2026-10-{d + 1:02d}'
        for i in range(6):
            x = [0.1 * i, 0., 0.]
            observations.append((day, str(i), x))
            sample.append((day, str(i), x, pattern(d, i)))
    shape = {'trainingId': digest(observations), 'center': [.25, 0., 0.], 'spread': [.15, 1., 1.]}
    cohort = {'start': sample[0][0], 'through': sample[-1][0], 'days': 20, 'trainingId': digest(sample)}
    return resolution.fit(sample, cohort, shape, observations), cohort, shape


def test_only_within_session_association_contributes_and_one_day_cannot_drive_the_tilt():
    uniform, _, _ = fit(lambda day, _: .01 if day < 10 else -.01)
    reversed_fit, _, _ = fit(lambda _, i: .01 if i < 3 else -.01)
    single, _, _ = fit(lambda day, i: .01 if day == 0 and i >= 3 else -.01)
    for model in (uniform, reversed_fit, single):
        assert model['strength'] == pytest.approx(0., abs=1.e-12)
    positive, cohort, shape = fit(lambda _, i: .01 if i >= 3 else -.01)
    assert positive['strength'] == resolution.MAX_LOG_ODDS
    assert resolution.valid(positive, cohort, shape)
    assert not resolution.valid(positive, {**cohort, 'trainingId': 'changed'}, shape)
    assert not resolution.valid(positive, cohort, {**shape, 'trainingId': 'changed'})
    altered = deepcopy(positive)
    altered['stats'][cohort['start']][0] = -.1
    assert not resolution.valid(altered, cohort, shape)
    altered['stats'][cohort['through'] + 'T10:00'] = altered['stats'].pop(cohort['through'])
    altered['statsId'] = digest(altered['stats'])
    assert not resolution.valid(altered, cohort, shape)


def test_prior_restores_non_flat_rise_rate_and_missing_score_does_not_manufacture_a_tilt():
    model = {'prior': {'flatRate': .10, 'upRate': .54}, 'strength': .06}
    bar = MinuteBar(ended_at='2026-12-25T09:35', open=10., high=10.02, low=10., close=10.02, amount=1.e6)
    # Non-flat rate .6, two ticks imply a tie mass .2, retained rise rate .48.
    expected = (.55 + .5 + (.48 - .5) / 3) / 2
    assert resolution.predict(model, .55, bar, None, None) == pytest.approx(expected)
    assert resolution.predict(model, .55, bar, 1., None) > expected
    assert resolution.predict(model, .55, bar, -1., None) < expected
    assert resolution.predict(model, .55, bar, -4., [980, 1002]) == pytest.approx(expected / 2)
    off_grid = bar.model_copy(update={'low': 9.999})
    assert resolution.predict(model, .55, off_grid, 1., None) == .55
    wide = bar.model_copy(update={'high': 10.64})
    assert resolution.predict(model, .55, wide, 0., None) > expected
