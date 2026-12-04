from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper.cross_daily_execution import match_open
from finscope_market_data.paper.engine import SHANGHAI, new_book


def test_daily_open_uses_previous_volume_and_open_only():
    end = datetime(2026, 9, 1, 9, 35, tzinfo=SHANGHAI)
    at = end.replace(minute=30).isoformat()
    book = new_book(20000.)
    book["pending"] = [dict(code="600001", side="BUY", available=at, budget=10000.),
                       dict(code="600002", side="BUY", available=at, budget=10000.),
                       dict(code="600003", side="BUY", available=at, budget=10000.)]
    raw = {"600001": SimpleNamespace(open=10., reference=10., prior_volume=30000, name="样本"),
           "600002": SimpleNamespace(open=11., reference=10., prior_volume=100000, name="涨停样本")}
    result = match_open(book, raw, end, end, 20000.)
    first, second, third = result["events"]
    assert first["quantity"] == 300
    assert first["price"] == pytest.approx(10.005)
    assert first["fee"] == 5
    assert second["reason"] == "开盘触及不利方向的估算涨跌停"
    assert third["reason"] == "缺少未复权日线开盘"
    book["pending"] = [dict(code="600001", side="SELL", available=at, budget=10000.)]
    assert match_open(book, raw, end, end, 20000.)["events"][0]["reason"] == "T+1 限制，可卖股数为零"
    assert book["positions"]["600001"]["price"] == 10.
