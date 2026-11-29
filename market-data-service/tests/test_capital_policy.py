from datetime import date, datetime
from types import SimpleNamespace
import pytest

from finscope_market_data.financial_statistics import daily_sample
from finscope_market_data.paper.capital_policy import as_of, scale_selection, timing


def test_raw_stock_ex_date_cannot_create_a_tail_loss_but_indices_allow_raw_closes():
    bars = [
        SimpleNamespace(trade_date=d, close=v, is_complete=True, adjustment="NONE")
        for d, v in [("2026-11-25", 20), ("2026-11-26", 10)]
    ]
    limits = date(2026, 11, 25), date(2026, 11, 26)
    assert daily_sample(bars, *limits, symbol="SH:601288")[0] == {}
    assert daily_sample(bars, *limits, symbol="SH:000300")[0][limits[1]][1] == -0.5


def test_before_close_decision_uses_prior_day_and_caps_relative_allocations():
    at = datetime.fromisoformat("2026-11-27T14:45:00+08:00")
    market = {"day": "2026-11-26", "trend": "DOWN", "vol20": 0.3, "breadth": None}
    series = {market["day"]: market, "2026-11-27": {"trend": "UP"}}
    assert as_of(series, at) is market
    source = {"targets": {"a": 0.40, "b": 0.20}}
    assert scale_selection(source, "TREND", "DYNAMIC", 0, market)["targets"] == pytest.approx(
        {"a": 0.35 * 2 / 3, "b": 0.35 / 3}
    )
    assert scale_selection(source, "TREND", "FIXED", 0, market)["targets"] == pytest.approx(source["targets"])
    assert scale_selection(source, "BREADTH", "MATCHED", 0.5, market)["skipped"]
    assert scale_selection({"targets": {}}, "BREADTH", "DYNAMIC", 0, None)["capital"]["target"] == 0
    assert timing("VOLATILITY", market) == 0.5
