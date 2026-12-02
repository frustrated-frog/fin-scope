import numpy as np
import pytest
from types import SimpleNamespace as Bar
from finscope_market_data.paper.alpha_session_research import residual_signal, ic
from finscope_market_data.paper.reversal_comparison import trading_hours


def test_residual_only_uses_prior_exposures():
    rng = np.random.default_rng(33)
    market = rng.normal(0, 0.01, 20)
    sector = rng.normal(0, 0.02, 20)
    returns = np.array([market * (i + 1) / 5 + sector for i in range(7)])
    before = residual_signal(returns, market)
    changed = returns.copy()
    changed[0, -3:] += 0.02
    assert abs(before[0]) < 1e-8 and residual_signal(changed, market)[0] > 0.055
    assert ic([1, 1, 4], [2, 2, 5]) == pytest.approx(1)


def test_intraday_attribution_tracks_held_cash_and_fee_separately():
    day = "2026-10-01"
    c = "000001"
    result = dict(
        capital=1000,
        net=0.095,
        fees=5,
        curve=[dict(day=day, net=0.095)],
        orders=[
            dict(
                action="成交",
                available=day + "T09:30",
                code=c,
                price=10,
                side="BUY",
                fee=5,
                quantity=100,
            )
        ],
    )
    bars = [[t, 10, 11, 10, 11, 10000] for t in ("10:00", "11:30", "14:30", "15:00")]
    s = Bar(days=lambda _: {day: bars})
    t = Bar(first=lambda *_: Bar(open=10), close=lambda *_: 11)
    actual = trading_hours(result, t, s)
    assert actual["complete"] and actual["buckets"]["开盘至10时"] == pytest.approx(0.1)
    assert not trading_hours(result, t, Bar(days=lambda _: {}))["complete"]


def test_timed_control_preserves_common_loss_exit_but_does_not_take_early_profits():
    from finscope_market_data.paper.reversal_comparison import timed_exit

    rule = timed_exit(3)
    assert rule("A06", 1, 0.05) is None
    assert rule("A06", 1, -0.07) and rule("A06", 1, 0, True)
    assert rule("A06", 3, 0) and timed_exit(1)("A06", 1, 0.02)
