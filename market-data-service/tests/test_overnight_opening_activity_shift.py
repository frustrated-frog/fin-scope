from math import exp, log

import pytest

from finscope_market_data.overnight import opening_activity_shift as shift
from finscope_market_data.overnight.models import MinuteBar

REF = (None, .02, 10_000_000.)


def bar(**values):
    row = dict(ended_at='2026-12-25T09:35', open=10., high=10.4, low=9.6, close=10.3, amount=40_000_000.)
    return MinuteBar(**{**row, **values})


def odds(p):
    return p / (1 - p)


def test_strong_shape_support_is_bounded_and_scaled_by_turnover():
    before = .495
    light = shift.predict(before, bar(amount=25_000_000), 1., REF, None)
    liquid = shift.predict(before, bar(amount=100_000_000), 1., REF, None)
    strongest = shift.predict(before, bar(amount=200_000_000), 3., REF, None)
    assert light < .5 < liquid < strongest
    assert odds(light) / odds(before) == pytest.approx(exp(.015))
    assert odds(liquid) / odds(before) == pytest.approx(exp(.03))
    assert odds(strongest) / odds(before) == pytest.approx(exp(.06))


def test_weak_shape_dampens_only_expanding_volume_and_range_with_a_nonnegative_bar():
    before = .506
    after = shift.predict(before, bar(close=10.), -.5, REF, None)
    assert after < .5
    assert odds(after) / odds(before) == pytest.approx(exp(-.06))
    assert odds(shift.predict(before, bar(), -4., REF, None)) / odds(before) == pytest.approx(exp(-.09))
    for quiet in [bar(close=9.99), bar(amount=10_000_000.), bar(amount=11_000_000.),
                  bar(high=10.1, low=9.9, close=10.05)]:
        assert shift.predict(before, quiet, -.5, REF, None) == before
    # Both ratios must be measured against their own median, with range normalized by open.
    measured = shift.predict(before, bar(amount=20_000_000.), -.5, REF, None)
    pressure = log(2) * log(4)
    assert odds(measured) / odds(before) == pytest.approx(exp(.03 * (-.5 - (2 * pressure - 1))))


@pytest.mark.parametrize('score', [0., .999999, None, float('nan')])
def test_neutral_or_missing_shape_preserves_prior_exactly(score):
    assert shift.predict(.5, bar(), score, REF, None) == .5


@pytest.mark.parametrize('reference', [None, (), (None, 0., 1.), (None, .02, float('inf'))])
def test_missing_or_invalid_reference_never_creates_a_signal(reference):
    assert shift.predict(.501, bar(), 1.3, reference, None) == .501


@pytest.mark.parametrize('score', [1.2, -.8])
def test_no_changes_at_ceiling_or_without_valid_price_or_turnover(score):
    for first, limits in [(bar(close=10.4), [960, 1040]), (bar(close=10.333), None),
                          (bar(amount=0.), None), (bar(open=10., low=10., high=10., close=10.), None)]:
        assert shift.predict(.502, first, score, REF, limits) == .502


def test_direction_changes_require_a_threshold_crossing_and_a_settled_label():
    data = [(.5, .51, .01), (.5, .51, 0.), (.51, .5, .01), (.51, .49, -.01),
            (.49, .50, .01), (.8, .82, -.01), (.52, .49, None)]
    rows = [{'prior': a, 'trial': b, 'move': y} for a, b, y in data]
    assert shift.changes(rows, 'prior', 'trial', 'move') == {
        'recovered': 1, 'falseAlarms': 1, 'missed': 1, 'avoided': 1,
    }
