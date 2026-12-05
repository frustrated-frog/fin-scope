from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.paper.engine import Rule, SHANGHAI
from finscope_market_data.paper.momentum_observed import frames, replay


def test_observed_frames_respect_stale_and_the_recorded_signal_clock():
    at = datetime(2026, 12, 3, 10, tzinfo=SHANGHAI)
    announced = at + timedelta(seconds=48)
    panel = {c: [SimpleNamespace(observed_at=at)] for c in ("600001", "600002")}
    record = dict(at=at.isoformat(), stale=["600002"], scores={"600001": 1., "600002": None},
                  events=[dict(action="信号", available=announced.isoformat())])
    [(end, history, ready, visible)] = list(frames(panel, [record]))
    assert end == at and ready == announced
    assert set(history) == visible == {"600001"}
    del record["stale"]
    assert set(next(frames(panel, [record]))[1]) == {"600001"}


def test_observed_scores_preserve_order_and_attribution_reconciles_with_pool():
    at = datetime(2026, 12, 3, 10, tzinfo=SHANGHAI)
    following = at + timedelta(minutes=10)
    panel = {"600001": [SimpleNamespace(observed_at=when, open=price, high=price+1, low=price-1,
                                       close=price, volume=100_000) for when, price in ((at, 10.), (following, 11.))]}
    rule = Rule(name="动量", hypothesis="原始分数与成交", entry=.8, exit=.1, slots=1,
                terms=[dict(feature="momentum", window=12, weight=1)])
    points = [dict(at=when.isoformat(), equity=10_000., scores={"600001": 1.}, events=[]) for when in (at, following)]
    result = replay(panel, points, rule, 10_000.)
    assert result["fills"] == 1 and result["scoreFrames"] == 2
    assert sum(result["attribution"].values()) == pytest.approx(10_000 * (result["net"] - result["benchmark"]))
    assert replay(panel, points, rule, 10_000., recorded_scores=False)["fills"] == 0
