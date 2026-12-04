from datetime import date
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_screen


def test_signal_at_close_cannot_earn_the_next_close_move():
    days = ["2026-11-24", "2026-11-25", "2026-11-26"]
    prices = dict(zip(days, [10., 20., 30.]))
    panel = SimpleNamespace(index=dict.fromkeys(days, 100.),
                            rows=lambda d: {"600000": {}},
                            close=lambda d, c: prices[d])
    program = SimpleNamespace(cadence="WEEKLY")

    class Runtime:
        def decide_cross_section(self, rows, day, *, control):
            return {} if control else {"600000": 1.}

    result = cross_screen.sample(panel, days, program, Runtime())
    assert result["curve"][0][1] == 1.
    assert result["curve"][1][1] < 1.
    assert result["net"] == pytest.approx(1.5 / 1.0008 - 1.)
    assert result["baseline"] == 0.
    assert result["distinctDecisions"] == 1


def test_holdout_restarts_in_cash_and_requires_requested_coverage():
    days = [f"2026-11-{d:02}" for d in range(1, 25)]
    panel = SimpleNamespace(days=days, index=dict.fromkeys(days, 100.),
                            rows=lambda d: {"600000": {}}, close=lambda d, c: 10.)
    program = SimpleNamespace(start=date(2026,11,1), cadence="DAILY", holdoutDays=12)
    runtime = SimpleNamespace(decide_cross_section=lambda *_, **__: {"600000": .9})
    development, holdout = cross_screen.evaluate(panel, program, runtime)
    assert development["end"] < holdout["start"]
    assert holdout["curve"][0][1:] == [1., 1.]
    program.holdoutDays = 13
    with pytest.raises(ValueError, match="样本"):
        cross_screen.evaluate(panel, program, runtime)


def test_disclosed_earnings_growth_is_the_provider_rate():
    import pandas as pd
    from finscope_market_data.paper.cross_panel import CrossPanel

    day, key = "2026-11-09", "SH:600000"
    panel = CrossPanel.__new__(CrossPanel)
    panel.members = {day: {key: {"code": "600000"}}}
    panel.prices = {key: {day: (10., 10., "QFQ", 10000.)}}
    panel.features = SimpleNamespace(frame=lambda members, day, cutoff: (
        pd.DataFrame({"industry": ["金融"]}, index=[key]),
        [{"effective": "2026-11-06T23:59:59", "profit": -.25}],
    ))
    [row] = panel.rows(day).values()
    assert row["earnings_yoy"] == -.25
    assert row["filing_age"] == 3
