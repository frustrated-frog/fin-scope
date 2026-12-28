from __future__ import annotations

from collections import deque
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
import asyncio

import pytest

from finscope_market_data.health import ProviderHealthRegistry
from finscope_market_data.models import (
    CapitalFlowData,
    CapitalFlowPoint,
    DailyBar,
    DataCapability,
    DataEnvelope,
    QualityStatus,
    StockProfile,
    StockQuote,
    StockSymbol,
)
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.router import ProviderRouter
from finscope_market_data.snapshot_store import SnapshotStore


class FakeProvider:
    def __init__(self, code: str, family: str, priority: int, outcomes: list[Any]) -> None:
        self.provider_code = code
        self.provider_family = family
        self.priority = priority
        self.capabilities = {DataCapability.QUOTE}
        self.outcomes = deque(outcomes)
        self.calls = 0
        self.requests: list[dict[str, Any]] = []

    def supports(self, capability: DataCapability, symbol: StockSymbol) -> bool:
        return capability in self.capabilities

    async def fetch(self, capability: DataCapability, symbol: StockSymbol, **kwargs: Any) -> Any:
        self.calls += 1
        self.requests.append(kwargs)
        outcome = self.outcomes.popleft()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def quote(symbol: StockSymbol, price: float) -> StockQuote:
    return StockQuote(
        symbol=symbol,
        name="贵州茅台",
        price=price,
        observed_at=datetime(2026, 7, 16, 10, 30, tzinfo=UTC),
    )


def daily_bars(
    symbol: StockSymbol,
    count: int,
    close_offset: float = 0,
    end: date | None = None,
) -> list[DailyBar]:
    first = (end - timedelta(days=count - 1)) if end else date(2025, 1, 1)
    return [
        DailyBar(
            symbol=symbol,
            trade_date=(first + timedelta(days=index)).isoformat(),
            open=100 + index,
            high=102 + index,
            low=99 + index,
            close=101 + index + close_offset,
            volume=1000 + index,
        )
        for index in range(count)
    ]


def make_router(
    tmp_path: Path,
    providers: list[FakeProvider],
    max_retries: int = 0,
) -> ProviderRouter:
    return ProviderRouter(
        providers=providers,
        snapshots=SnapshotStore(tmp_path / "snapshots.db"),
        health=ProviderHealthRegistry(failure_threshold=2, open_seconds=60),
        max_retries=max_retries,
        retry_delay_seconds=0,
    )


@pytest.mark.asyncio
async def test_router_closes_unique_provider_http_clients(tmp_path: Path) -> None:
    class HttpClient:
        def __init__(self) -> None:
            self.close_calls = 0

        async def aclose(self) -> None:
            self.close_calls += 1

    shared = HttpClient()
    first = FakeProvider("FIRST", "A", 10, [])
    second = FakeProvider("SECOND", "B", 20, [])
    first.http = shared
    second.http = shared
    router = make_router(tmp_path, [first, second])

    await router.aclose()

    assert shared.close_calls == 1


@pytest.mark.asyncio
async def test_router_returns_primary_and_persists_last_good_snapshot(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    primary = FakeProvider("PRIMARY", "A", 10, [quote(symbol, 1480.5)])
    service = make_router(tmp_path, [primary])

    result = await service.fetch(DataCapability.QUOTE, symbol)

    assert result.quality_status is QualityStatus.FRESH_PRIMARY
    assert result.source_code == "PRIMARY"
    assert result.data.price == 1480.5
    stored = service.snapshots.load(DataCapability.QUOTE, symbol)
    assert stored is not None
    assert stored.data.price == 1480.5


@pytest.mark.asyncio
async def test_cancelled_write_does_not_let_older_snapshot_overwrite_newer_one(tmp_path, monkeypatch):
    from threading import Event

    symbol = StockSymbol(market="SH", code="600519")
    primary = FakeProvider("PRIMARY", "A", 10, [daily_bars(symbol, 3), daily_bars(symbol, 3, 5)])
    primary.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [primary])
    save = router.snapshots.save
    entered, release = Event(), Event()
    completed = []

    def save_in_order(envelope):
        price = envelope.data[-1].close
        if price == 103:
            entered.set()
            assert release.wait(5)
        save(envelope)
        completed.append(price)

    monkeypatch.setattr(router.snapshots, "save", save_in_order)
    first = asyncio.create_task(router.fetch(DataCapability.DAILY_BARS, symbol, force_refresh=True))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(router.fetch(DataCapability.DAILY_BARS, symbol, force_refresh=True))
        async with asyncio.timeout(2):
            while primary.calls != 2:
                await asyncio.sleep(0)
        assert not completed and not second.done()
    finally:
        release.set()
    await asyncio.wait_for(second, 3)
    assert completed == [103, 108]
    assert router.snapshots.load(DataCapability.DAILY_BARS, symbol).data[-1].close == 108


@pytest.mark.asyncio
async def test_failed_snapshot_does_not_retry_provider_or_hold_write_slot(tmp_path, monkeypatch):
    import sqlite3

    symbol = StockSymbol(market="SH", code="600519")
    primary = FakeProvider("PRIMARY", "A", 10, [quote(symbol, 51), quote(symbol, 52)])
    router = make_router(tmp_path, [primary], max_retries=1)
    save = router.snapshots.save

    def busy(_):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(router.snapshots, "save", busy)
    result = await router.fetch(DataCapability.QUOTE, symbol)
    assert result.quality_status is QualityStatus.FRESH_PRIMARY
    assert result.warnings == ["数据已获取，但本地快照保存失败"]
    assert primary.calls == 1
    monkeypatch.setattr(router.snapshots, "save", save)
    await asyncio.wait_for(router.fetch(DataCapability.QUOTE, symbol), 2)
    assert router.snapshots.load(DataCapability.QUOTE, symbol).data.price == 52


@pytest.mark.asyncio
async def test_daily_cache_busy_uses_online_without_overwriting_unread_history(tmp_path, monkeypatch):
    import sqlite3
    from unittest.mock import Mock

    symbol = StockSymbol(market="SH", code="600519")
    primary = FakeProvider("PRIMARY", "A", 10, [daily_bars(symbol, 2)])
    primary.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [primary])
    busy = sqlite3.OperationalError("busy")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT
    read, save = Mock(side_effect=busy), Mock()
    monkeypatch.setattr(router.snapshots, "load", read)
    monkeypatch.setattr(router.snapshots, "save", save)
    result = await router.fetch(DataCapability.DAILY_BARS, symbol)
    assert result.quality_status is QualityStatus.FRESH_PRIMARY
    assert len(result.data) == 2 and "未覆盖" in result.warnings[0]
    assert primary.calls == 1
    read.assert_called_once()
    save.assert_not_called()


@pytest.mark.parametrize("capability", [DataCapability.QUOTE, DataCapability.DAILY_BARS, DataCapability.MINUTE_BARS])
async def test_busy_fallback_is_not_reported_as_absent_or_provider_fault(tmp_path, monkeypatch, capability):
    import sqlite3

    symbol = StockSymbol(market="SH", code="600519")
    router = make_router(tmp_path, [])

    def locked(*args):
        error = sqlite3.OperationalError("locked")
        error.sqlite_errorcode = sqlite3.SQLITE_LOCKED
        raise error

    monkeypatch.setattr(router.snapshots, "load", locked)
    monkeypatch.setattr(router.snapshots, "load_scoped", locked)
    result = await router.fetch(capability, symbol)
    assert result.quality_status is QualityStatus.UNAVAILABLE
    assert result.data is None and not result.attempts
    assert "繁忙" in result.warnings[0] and "不存在" not in result.warnings[0]


async def test_missing_snapshot_schema_is_not_treated_as_lock_contention(tmp_path, monkeypatch):
    import sqlite3

    router = make_router(tmp_path, [])

    def broken(*args):
        raise sqlite3.OperationalError("no such table")

    monkeypatch.setattr(router.snapshots, "load", broken)
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        await router.fetch(DataCapability.DAILY_BARS, StockSymbol(market="SH", code="600519"))


@pytest.mark.asyncio
async def test_router_switches_to_backup_provider(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    primary = FakeProvider("PRIMARY", "A", 10, [ProviderError("TIMEOUT", "timeout")])
    backup = FakeProvider("BACKUP", "B", 20, [quote(symbol, 1481.0)])

    result = await make_router(tmp_path, [primary, backup]).fetch(DataCapability.QUOTE, symbol)

    assert result.quality_status is QualityStatus.FRESH_FALLBACK
    assert result.source_code == "BACKUP"
    assert [attempt.success for attempt in result.attempts] == [False, True]


@pytest.mark.asyncio
async def test_required_minute_flow_skips_daily_only_provider(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    observed = datetime(2026, 7, 16, 10, 30, tzinfo=UTC)
    daily_only = FakeProvider(
        "DAILY_ONLY",
        "EASTMONEY",
        10,
        [CapitalFlowData(daily_points=[CapitalFlowPoint(
            symbol=symbol,
            granularity="DAY_1",
            observed_at=observed,
            main_net_inflow=1,
        )])],
    )
    minute_backup = FakeProvider(
        "MINUTE_BACKUP",
        "EASTMONEY",
        20,
        [CapitalFlowData(minute_points=[CapitalFlowPoint(
            symbol=symbol,
            granularity="MINUTE_1",
            observed_at=observed,
            main_net_inflow=2,
        )])],
    )
    daily_only.capabilities = {DataCapability.CAPITAL_FLOW}
    minute_backup.capabilities = {DataCapability.CAPITAL_FLOW}

    result = await make_router(tmp_path, [daily_only, minute_backup]).fetch(
        DataCapability.CAPITAL_FLOW,
        symbol,
        require_minute=True,
    )

    assert result.source_code == "MINUTE_BACKUP"
    assert [attempt.error_type for attempt in result.attempts] == ["MINUTE_DATA_UNAVAILABLE", None]


@pytest.mark.asyncio
async def test_capital_flow_falls_back_to_independent_daily_source_without_minute_requirement(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    observed = datetime(2026, 7, 28, 15, 0, tzinfo=UTC)
    eastmoney = FakeProvider(
        "EASTMONEY_DIRECT",
        "EASTMONEY",
        10,
        [ProviderError("ALL_FUND_FLOW_SOURCES_FAILED", "push2 unavailable", False)],
    )
    sina = FakeProvider(
        "SINA_CAPITAL_FLOW",
        "SINA",
        20,
        [CapitalFlowData(
            daily_points=[CapitalFlowPoint(
                symbol=symbol,
                granularity="DAY_1",
                observed_at=observed,
                main_net_inflow=1,
            )],
            warnings=["SINA_DAILY_FLOW_ONLY"],
        )],
    )
    eastmoney.capabilities = {DataCapability.CAPITAL_FLOW}
    sina.capabilities = {DataCapability.CAPITAL_FLOW}

    result = await make_router(tmp_path, [eastmoney, sina]).fetch(
        DataCapability.CAPITAL_FLOW,
        symbol,
        require_minute=False,
    )

    assert result.quality_status is QualityStatus.PARTIAL_FRESH
    assert result.source_code == "SINA_CAPITAL_FLOW"
    assert result.source_family == "SINA"
    assert len(result.data.daily_points) == 1
    assert [attempt.provider_code for attempt in result.attempts] == [
        "EASTMONEY_DIRECT",
        "SINA_CAPITAL_FLOW",
    ]


@pytest.mark.asyncio
async def test_provider_family_selection_calls_only_requested_independent_source(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SZ", code="000001")
    tencent = FakeProvider("TENCENT", "TENCENT", 10, [quote(symbol, 10.0)])
    tdx = FakeProvider("PYTDX", "TDX", 25, [quote(symbol, 10.2)])

    result = await make_router(tmp_path, [tencent, tdx]).fetch(
        DataCapability.QUOTE,
        symbol,
        provider_mode=True,
        provider_family="TDX",
    )

    assert result.source_code == "PYTDX"
    assert result.data.price == 10.2
    assert tencent.calls == 0
    assert tdx.calls == 1


@pytest.mark.asyncio
async def test_router_returns_stale_snapshot_when_all_online_sources_fail(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    service = make_router(tmp_path, [FakeProvider("PRIMARY", "A", 10, [quote(symbol, 1480.5)])])
    await service.fetch(DataCapability.QUOTE, symbol)

    service.providers = [FakeProvider("PRIMARY", "A", 10, [ProviderError("HTTP_503", "down")])]
    result = await service.fetch(DataCapability.QUOTE, symbol)

    assert result.quality_status is QualityStatus.STALE_FALLBACK
    assert result.data.price == 1480.5
    assert result.stale_age_seconds is not None
    assert "在线数据源不可用" in result.warnings[0]


@pytest.mark.asyncio
async def test_router_returns_unavailable_without_snapshot(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SZ", code="000001")
    provider = FakeProvider("PRIMARY", "A", 10, [ProviderError("SCHEMA_DRIFT", "changed", False)])

    result = await make_router(tmp_path, [provider]).fetch(DataCapability.QUOTE, symbol)

    assert result.quality_status is QualityStatus.UNAVAILABLE
    assert result.data is None
    assert result.attempts[0].error_type == "SCHEMA_DRIFT"


@pytest.mark.asyncio
async def test_router_retries_retryable_failure_once(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SZ", code="000001")
    provider = FakeProvider(
        "PRIMARY",
        "A",
        10,
        [ProviderError("TIMEOUT", "slow"), quote(symbol, 11.23)],
    )

    result = await make_router(tmp_path, [provider], max_retries=1).fetch(DataCapability.QUOTE, symbol)

    assert result.quality_status is QualityStatus.FRESH_PRIMARY
    assert provider.calls == 2
    assert result.attempts[0].retry_count == 1


@pytest.mark.asyncio
async def test_provider_mode_makes_one_attempt_without_retry_backup_or_snapshot(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SZ", code="000001")
    primary = FakeProvider(
        "PRIMARY",
        "A",
        10,
        [ProviderError("TIMEOUT", "slow"), quote(symbol, 11.23)],
    )
    backup = FakeProvider("BACKUP", "B", 20, [quote(symbol, 11.24)])
    router = make_router(tmp_path, [primary, backup], max_retries=1)

    result = await router.fetch(DataCapability.QUOTE, symbol, provider_mode=True)

    assert result.quality_status is QualityStatus.UNAVAILABLE
    assert primary.calls == 1
    assert backup.calls == 0
    assert result.attempts[0].retry_count == 0
    assert router.snapshots.load(DataCapability.QUOTE, symbol) is None


@pytest.mark.asyncio
async def test_router_skips_provider_after_circuit_opens(tmp_path: Path) -> None:
    symbol = StockSymbol(market="BJ", code="920002")
    failed = FakeProvider(
        "PRIMARY",
        "A",
        10,
        [ProviderError("TIMEOUT", "slow"), ProviderError("TIMEOUT", "slow")],
    )
    service = make_router(tmp_path, [failed])

    await service.fetch(DataCapability.QUOTE, symbol)
    await service.fetch(DataCapability.QUOTE, symbol)
    third = await service.fetch(DataCapability.QUOTE, symbol)

    assert failed.calls == 2
    assert third.quality_status is QualityStatus.UNAVAILABLE
    assert third.warnings == ["没有健康且支持该能力的数据源，且不存在历史快照"]


@pytest.mark.asyncio
async def test_router_keeps_fallback_quality_when_primary_circuit_is_open(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    primary = FakeProvider(
        "PRIMARY",
        "A",
        10,
        [ProviderError("TIMEOUT", "slow"), ProviderError("TIMEOUT", "slow")],
    )
    backup = FakeProvider(
        "BACKUP",
        "B",
        20,
        [quote(symbol, 1480.0), quote(symbol, 1481.0), quote(symbol, 1482.0)],
    )
    service = make_router(tmp_path, [primary, backup])

    await service.fetch(DataCapability.QUOTE, symbol)
    await service.fetch(DataCapability.QUOTE, symbol)
    third = await service.fetch(DataCapability.QUOTE, symbol)

    assert primary.calls == 2
    assert third.source_code == "BACKUP"
    assert third.quality_status is QualityStatus.FRESH_FALLBACK
    assert third.warnings == ["首选数据源不可用，已自动使用备用数据源"]


def test_health_circuit_is_isolated_by_provider_capability() -> None:
    symbol = StockSymbol(market="SH", code="600519")
    provider = FakeProvider("PRIMARY", "A", 10, [])
    provider.capabilities = {DataCapability.QUOTE, DataCapability.PROFILE}
    health = ProviderHealthRegistry(failure_threshold=2, open_seconds=60)

    health.record_failure(provider, DataCapability.QUOTE, ProviderError("TIMEOUT", "slow"))
    health.record_failure(provider, DataCapability.QUOTE, ProviderError("TIMEOUT", "slow"))

    assert health.is_available(provider, DataCapability.QUOTE) is False
    assert health.is_available(provider, DataCapability.PROFILE) is True
    assert provider.supports(DataCapability.QUOTE, symbol)


@pytest.mark.asyncio
async def test_router_isolates_capabilities_within_same_provider_family(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")

    class FamilyProvider:
        provider_code = "MULTI"
        provider_family = "SHARED_UPSTREAM"
        priority = 10
        capabilities = {DataCapability.QUOTE, DataCapability.PROFILE}

        def __init__(self) -> None:
            self.active = 0
            self.max_active = 0

        def supports(self, capability: DataCapability, stock: StockSymbol) -> bool:
            return capability in self.capabilities

        async def fetch(self, capability: DataCapability, stock: StockSymbol, **kwargs: Any) -> Any:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1
            if capability is DataCapability.QUOTE:
                return quote(stock, 1480.5)
            return StockProfile(symbol=stock, name="贵州茅台")

    provider = FamilyProvider()
    service = ProviderRouter(
        providers=[provider],
        snapshots=SnapshotStore(tmp_path / "snapshots.db"),
        health=ProviderHealthRegistry(),
        max_retries=0,
    )

    await asyncio.gather(
        service.fetch(DataCapability.QUOTE, symbol),
        service.fetch(DataCapability.PROFILE, symbol),
    )

    assert provider.max_active == 2


@pytest.mark.asyncio
async def test_daily_bar_fact_time_uses_last_trade_date_instead_of_retrieval_time(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    bars = [
        DailyBar(
            symbol=symbol,
            trade_date="2026-07-16",
            open=1475,
            high=1490,
            low=1470,
            close=1480.5,
            volume=1000,
            amount=1_480_500,
            adjustment="QFQ",
        )
    ]
    provider = FakeProvider("PRIMARY", "EASTMONEY", 10, [bars])
    provider.capabilities = {DataCapability.DAILY_BARS}

    result = await make_router(tmp_path, [provider]).fetch(
        DataCapability.DAILY_BARS,
        symbol,
    )

    assert result.as_of is not None
    assert result.as_of.isoformat() == "2026-07-16T15:00:00+08:00"


@pytest.mark.asyncio
async def test_daily_bars_cache_canonical_250_and_slice_without_repeated_provider_calls(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    provider = FakeProvider("PRIMARY", "EASTMONEY", 10, [daily_bars(symbol, 250)])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])

    first = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=120)
    second = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=60)

    assert provider.calls == 1
    assert provider.requests == [{"limit": 250}]
    assert len(first.data) == 120
    assert len(second.data) == 60
    stored = router.snapshots.load(DataCapability.DAILY_BARS, symbol)
    assert stored is not None
    assert len(stored.data) == 250


@pytest.mark.asyncio
async def test_daily_bars_refetch_when_fresh_cache_does_not_cover_longer_request(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    provider = FakeProvider(
        "PRIMARY",
        "EASTMONEY",
        10,
        [daily_bars(symbol, 250), daily_bars(symbol, 2500)],
    )
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])

    short = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=120)
    long = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=2500)

    assert len(short.data) == 120
    assert len(long.data) == 2500
    assert provider.requests == [{"limit": 250}, {"limit": 2500}]


@pytest.mark.asyncio
async def test_daily_bars_remember_provider_was_asked_for_all_available_history(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SZ", code="001309")
    provider = FakeProvider("PRIMARY", "EASTMONEY", 10, [daily_bars(symbol, 120)])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])

    first = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=5000)
    second = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=5000)

    assert len(first.data) == 120
    assert len(second.data) == 120
    assert provider.requests == [{"limit": 5000}]


@pytest.mark.asyncio
async def test_daily_bars_force_refresh_replaces_the_cached_snapshot(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SZ", code="001309")
    provider = FakeProvider(
        "PRIMARY",
        "EASTMONEY",
        10,
        [daily_bars(symbol, 250), daily_bars(symbol, 250, close_offset=10)],
    )
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])

    cached = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=120)
    refreshed = await router.fetch(
        DataCapability.DAILY_BARS,
        symbol,
        limit=120,
        force_refresh=True,
    )

    assert provider.calls == 2
    assert refreshed.data[-1].close == cached.data[-1].close + 10
    stored = router.snapshots.load(DataCapability.DAILY_BARS, symbol)
    assert stored is not None
    assert stored.data[-1].close == refreshed.data[-1].close


@pytest.mark.parametrize("forced", [False, True])
async def test_short_daily_request_extends_history_across_weekend_without_splicing_prices(tmp_path, forced):
    symbol = StockSymbol(market="SH", code="601318")
    friday, monday = date(2026, 12, 25), date(2026, 12, 28)
    old = daily_bars(symbol, 620, end=friday)
    # The new series changes the adjustment basis for older rows and adds Monday only.
    whole = daily_bars(symbol, 620, 3, end=friday) + daily_bars(symbol, 1, end=monday)
    provider = FakeProvider("PRIMARY", "A", 10, [old, whole])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])
    now = datetime(2026, 12, 25, 10, tzinfo=UTC)
    router._now_provider = lambda: now
    await router.fetch(DataCapability.DAILY_BARS, symbol, limit=620)
    now += timedelta(days=3)
    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=30, force_refresh=forced)
    assert provider.requests == [{"limit": 620}, {"limit": 623}]
    assert result.data == whole[-30:] and not result.warnings
    assert router.snapshots.load(DataCapability.DAILY_BARS, symbol).data == whole
    assert (await router.fetch(DataCapability.DAILY_BARS, symbol, limit=610)).data == whole[-610:]
    assert provider.calls == 2


@pytest.mark.parametrize("regression", ["short", "shift", "gap", "duplicate", "partial", "adjustment", "amount"])
async def test_weak_online_result_cannot_replace_complete_research_history(tmp_path, regression):
    symbol = StockSymbol(market="SZ", code="002131")
    now = datetime(2026, 12, 28, 10, tzinfo=UTC)
    old = [bar.model_copy(update={"adjustment": "QFQ", "amount": 800.})
           for bar in daily_bars(symbol, 420, end=now.date() - timedelta(days=1))]
    new = [*old, old[-1].model_copy(update={"trade_date": now.date().isoformat()})]
    if regression == "short":
        new = new[-250:]
    elif regression == "shift":
        new = new[1:]
    elif regression == "gap":
        new.pop(3)
    elif regression == "duplicate":
        new[7] = new[6]
    else:
        change = {"partial": {"is_complete": False}, "adjustment": {"adjustment": "NONE"}, "amount": {"amount": None}}
        new[4] = old[4].model_copy(update=change[regression])
    provider = FakeProvider("PRIMARY", "A", 10, [old, new])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])
    router._now_provider = lambda: now
    await router.fetch(DataCapability.DAILY_BARS, symbol, limit=420)
    rev = router.snapshots.daily_bar_revision()
    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=10, force_refresh=True)
    assert result.data == new[-10:] and any("保留原快照" in w for w in result.warnings)
    assert result.attempts[-1].success and provider.calls == 2
    assert router.snapshots.daily_bar_revision() == rev
    assert router.snapshots.load(DataCapability.DAILY_BARS, symbol).data == old


async def test_daily_writer_checks_other_process_expansion_after_provider_started(tmp_path):
    symbol = StockSymbol(market="SH", code="600001")
    old = daily_bars(symbol, 620)
    provider = FakeProvider("PRIMARY", "A", 10, [old[-250:]])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])
    other = SnapshotStore(router.snapshots.path)
    fetch = provider.fetch

    async def fetch_after_long_request(*args, **kwargs):
        other.save(DataEnvelope(capability=DataCapability.DAILY_BARS, symbol=symbol,
                                quality_status=QualityStatus.FRESH_PRIMARY, coverage_limit=620,
                                data=old, retrieved_at=datetime.now(UTC)))
        return await fetch(*args, **kwargs)

    provider.fetch = fetch_after_long_request
    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=40, force_refresh=True)
    assert provider.requests == [{"limit": 250}]
    assert len(result.data) == 40 and "保留原快照" in result.warnings[-1]
    assert other.daily_bar_count(symbol) == 620 and other.daily_bar_revision() == 1


async def test_busy_forced_daily_refresh_cannot_skip_the_storage_guard(tmp_path, monkeypatch):
    import sqlite3
    from unittest.mock import Mock

    symbol = StockSymbol(market="SH", code="601318")
    provider = FakeProvider("PRIMARY", "A", 10, [daily_bars(symbol, 10)])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = make_router(tmp_path, [provider])
    busy = sqlite3.OperationalError("busy")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    save = Mock()
    monkeypatch.setattr(router.snapshots, "daily_refresh_limit", Mock(side_effect=busy))
    monkeypatch.setattr(router.snapshots, "save", save)
    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=2, force_refresh=True)
    assert len(result.data) == 2 and "无法核对历史长度" in result.warnings[0]
    save.assert_not_called()


def test_online_daily_limit_rolls_off_only_the_earliest_history_at_the_hard_cap(tmp_path):
    from finscope_market_data.snapshot_store import DAILY_HISTORY_LIMIT

    symbol = StockSymbol(market="SH", code="601318")
    today = date(2026, 12, 28)
    bars = daily_bars(symbol, DAILY_HISTORY_LIMIT + 2, end=today)
    store = SnapshotStore(tmp_path / "snapshots.db")
    snapshot = DataEnvelope(capability=DataCapability.DAILY_BARS, symbol=symbol, quality_status=QualityStatus.FRESH_PRIMARY,
                            coverage_limit=DAILY_HISTORY_LIMIT, data=bars[:-2], retrieved_at=datetime.now(UTC))
    assert store.save(snapshot)
    assert store.daily_refresh_limit(symbol, today) == DAILY_HISTORY_LIMIT
    assert not store.save(snapshot.model_copy(update={"data": [*bars[1:5], *bars[6:]]}))
    assert store.save(snapshot.model_copy(update={"data": bars[2:]}))
    assert store.load(DataCapability.DAILY_BARS, symbol).data == bars[2:]
    assert store.daily_bar_revision() == 2


@pytest.mark.asyncio
async def test_concurrent_daily_bar_cache_misses_share_one_provider_request(tmp_path: Path) -> None:
    symbol = StockSymbol(market="SH", code="600519")

    class SlowDailyProvider:
        provider_code = "PRIMARY"
        provider_family = "EASTMONEY"
        priority = 10
        capabilities = {DataCapability.DAILY_BARS}

        def __init__(self) -> None:
            self.calls = 0

        def supports(self, capability: DataCapability, stock: StockSymbol) -> bool:
            return capability in self.capabilities

        async def fetch(self, capability: DataCapability, stock: StockSymbol, **kwargs: Any) -> Any:
            self.calls += 1
            await asyncio.sleep(0.02)
            return daily_bars(stock, kwargs["limit"])

    provider = SlowDailyProvider()
    router = ProviderRouter(
        providers=[provider],
        snapshots=SnapshotStore(tmp_path / "snapshots.db"),
        health=ProviderHealthRegistry(),
        max_retries=0,
    )

    first, second = await asyncio.gather(
        router.fetch(DataCapability.DAILY_BARS, symbol, limit=120),
        router.fetch(DataCapability.DAILY_BARS, symbol, limit=120),
    )

    assert provider.calls == 1
    assert len(first.data) == 120
    assert len(second.data) == 120


@pytest.mark.asyncio
async def test_daily_bar_snapshot_with_expected_trade_date_stays_fresh_without_ttl(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    now = datetime(2026, 8, 6, 2, 0, tzinfo=UTC)  # 上海时间周四 10:00
    provider = FakeProvider("PRIMARY", "EASTMONEY", 10, [])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = ProviderRouter(
        providers=[provider],
        snapshots=SnapshotStore(tmp_path / "snapshots.db"),
        health=ProviderHealthRegistry(),
        max_retries=0,
        now_provider=lambda: now,
    )
    router.snapshots.save(DataEnvelope(
        capability=DataCapability.DAILY_BARS,
        symbol=symbol,
        quality_status=QualityStatus.FRESH_PRIMARY,
        source_code="PRIMARY",
        source_family="EASTMONEY",
        as_of=datetime(2026, 8, 5, 7, 0, tzinfo=UTC),
        retrieved_at=now - timedelta(days=2),
        data=daily_bars(symbol, 250, end=date(2026, 8, 5)),
    ))

    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=120)

    assert provider.calls == 0
    assert len(result.data) == 120
    assert result.data[-1].trade_date == "2026-08-05"


@pytest.mark.asyncio
async def test_daily_bar_snapshot_refreshes_after_close_when_latest_trade_date_is_missing(
    tmp_path: Path,
) -> None:
    symbol = StockSymbol(market="SH", code="600519")
    now = datetime(2026, 8, 6, 8, 0, tzinfo=UTC)  # 上海时间周四 16:00
    provider = FakeProvider(
        "PRIMARY",
        "EASTMONEY",
        10,
        [daily_bars(symbol, 250, end=date(2026, 8, 6))],
    )
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = ProviderRouter(
        providers=[provider],
        snapshots=SnapshotStore(tmp_path / "snapshots.db"),
        health=ProviderHealthRegistry(),
        max_retries=0,
        now_provider=lambda: now,
    )
    router.snapshots.save(DataEnvelope(
        capability=DataCapability.DAILY_BARS,
        symbol=symbol,
        quality_status=QualityStatus.FRESH_PRIMARY,
        source_code="PRIMARY",
        source_family="EASTMONEY",
        as_of=datetime(2026, 8, 5, 7, 0, tzinfo=UTC),
        retrieved_at=datetime(2026, 8, 6, 2, 0, tzinfo=UTC),  # 当日上午 10:00 获取
        data=daily_bars(symbol, 250, end=date(2026, 8, 5)),
    ))

    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=120)

    assert provider.calls == 1
    assert result.data[-1].trade_date == "2026-08-06"


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed_minutes, expected_calls", [(14, 0), (16, 1)])
async def test_lagging_after_close_snapshot_retries_after_fifteen_minutes(
    tmp_path: Path, elapsed_minutes: int, expected_calls: int,
) -> None:
    symbol = StockSymbol(market="SH", code="000300")
    retrieved = datetime(2026, 10, 12, 7, 30, tzinfo=UTC)
    provider = FakeProvider("PRIMARY", "EASTMONEY", 10, [
        daily_bars(symbol, 250, end=date(2026, 10, 12))
    ])
    provider.capabilities = {DataCapability.DAILY_BARS}
    router = ProviderRouter(
        providers=[provider], snapshots=SnapshotStore(tmp_path / "snapshots.db"),
        health=ProviderHealthRegistry(), max_retries=0,
        now_provider=lambda: retrieved + timedelta(minutes=elapsed_minutes),
    )
    router.snapshots.save(DataEnvelope(
        capability=DataCapability.DAILY_BARS, symbol=symbol,
        quality_status=QualityStatus.FRESH_FALLBACK, source_code="SINA", source_family="SINA",
        as_of=datetime(2026, 10, 9, 7, 0, tzinfo=UTC), retrieved_at=retrieved,
        data=daily_bars(symbol, 250, end=date(2026, 10, 9)),
    ))
    result = await router.fetch(DataCapability.DAILY_BARS, symbol, limit=180)
    assert provider.calls == expected_calls
    assert result.data[-1].trade_date == ("2026-10-12" if expected_calls else "2026-10-09")
