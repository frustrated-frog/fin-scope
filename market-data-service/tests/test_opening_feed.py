from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.paper.opening_feed import OpeningFeed, attach_quote_audit
from finscope_market_data.providers.tencent_minutes import TencentMinuteBarProvider


class MinuteHttp:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.urls = []

    async def get_json(self, _, url, *, params, headers):
        self.urls.append(url)
        assert params["param"] == "sh601328,m5,,6"
        return {"code": 0, "data": {"sh601328": {"m5": [next(self.rows)]}}}


@pytest.mark.asyncio
async def test_opening_uses_backup_when_primary_returns_previous_day_and_shares_quote():
    now = datetime.fromisoformat("2026-12-03T09:35:10+08:00")
    http = MinuteHttp([
        ["202612021500", 9, 9, 10, 8, 10],
        ["202612030935", 9, 9.1, 10, 8, 20],
    ])
    feed = OpeningFeed(lambda: SimpleNamespace(providers=[TencentMinuteBarProvider(http)]))
    quotes, traces = await feed.collect({"601328"}, now, lambda: now)
    assert quotes["601328"].volume == 2000
    assert traces["601328"][0]["latestBar"].startswith("2026-12-02")
    assert traces["601328"][1]["result"] == "取得合格行情"
    assert (await feed.collect({"601328"}, now, lambda: now))[0] == quotes
    assert len(http.urls) == 2


@pytest.mark.asyncio
async def test_opening_reports_missing_volume_and_does_not_fetch_after_cutoff():
    now = datetime.fromisoformat("2026-12-03T09:39:20+08:00")
    http = MinuteHttp([["202612030935", 9, 9, 10, 8, 0]] * 2)
    feed = OpeningFeed(lambda: SimpleNamespace(providers=[TencentMinuteBarProvider(http)]))
    quotes, traces = await feed.collect({"601328"}, now, lambda: now)
    event = dict(code="601328", action="未成交", reason="缺少可信开盘成交量")
    attach_quote_audit([event], quotes, traces)
    assert event["reason"] == "首根五分钟线没有可信成交量"
    assert len(event["openingQuotes"]) == 2
    late = now + timedelta(minutes=1)
    assert await feed.collect({"601328"}, late, lambda: late) == ({}, {})
    assert len(http.urls) == 2


def test_quote_audit_survives_waiting_without_starting_partial_matching_early():
    from finscope_market_data.paper.opening_feed import ready_to_match, record_attempts

    at = datetime.fromisoformat("2026-12-03T09:39:10+08:00")
    codes = {"601328", "000883"}
    plan = {}
    trace = {"601328": [dict(host="primary", requestedAt=at.isoformat(), result="取得合格行情")]}
    assert record_attempts(plan, trace)
    assert not record_attempts(plan, trace)
    assert plan["openingQuoteAttempts"] == trace
    bars = {"601328": object()}
    assert not ready_to_match(codes, bars, at, at)
    assert ready_to_match(codes, bars, at, at + timedelta(seconds=20))
    assert not ready_to_match(codes, bars, at, at + timedelta(minutes=1))
