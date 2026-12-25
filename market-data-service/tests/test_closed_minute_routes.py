"""Route live paper requests through independent, rate-limited Tencent endpoints."""
import asyncio
import socket
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from finscope_market_data.app import build_router
from finscope_market_data.health import ProviderHealthRegistry
from finscope_market_data.models import DataCapability, QualityStatus, StockSymbol
from finscope_market_data.paper.decision_inputs import QuoteWindow
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.tencent_minutes import (
    MINUTE_HOSTS,
    TencentMinuteBarProvider,
)
from finscope_market_data.router import ProviderRouter
from finscope_market_data.settings import Settings
from finscope_market_data.snapshot_store import SnapshotStore

BARS = DataCapability.MINUTE_BARS
SYMBOL = StockSymbol(market="SH", code="600000")
END = datetime.fromisoformat("2026-12-25T14:05:00+08:00")
PREVIOUS = ["202612251400", 10, 9.9, 11, 9, 5]
TARGET = ["202612251405", 10, 10.1, 11, 9, 10]
NEXT = ["202612251410", 10, 10.5, 11, 9, 15]


class Http:
    def __init__(self, *outcomes):
        self.outcomes = iter(outcomes)
        self.routes = []
        self.closed = 0

    async def get_json(self, code, url, **kwargs):
        self.routes.append(next(i for i, host in enumerate(MINUTE_HOSTS) if url.startswith(host + "/")))
        assert kwargs["params"] == {"param": "sh600000,m5,,320"}
        rows = next(self.outcomes)
        if isinstance(rows, Exception):
            raise rows
        return {"code": 0, "data": {"sh600000": {"m5": rows}}}

    async def aclose(self):
        self.closed += 1


def routing(tmp_path, *outcomes, threshold=3):
    http = Http(*outcomes)
    minute = TencentMinuteBarProvider(http)
    router = ProviderRouter(
        [minute, *minute.closed_endpoints()], SnapshotStore(tmp_path / "minute.db"),
        ProviderHealthRegistry(failure_threshold=threshold),
        now_provider=lambda: END + timedelta(seconds=35),
    )
    return router, http


async def live(router, end=END):
    return await router.fetch(BARS, SYMBOL, frequency=5, limit=320, required_close=end)


async def test_production_wiring_shares_throttling_and_skips_backup_for_complete_primary(tmp_path, monkeypatch):
    router = build_router(Settings(data_dir=tmp_path, fuyao_api_key=""))
    try:
        providers = [p for p in router.providers if p.supports(BARS, SYMBOL)]
        assert len(providers) == 3 and len({id(p.http) for p in providers}) == 1
        http = Http([TARGET, PREVIOUS, NEXT])
        monkeypatch.setattr(providers[0].http, "get_json", http.get_json)
        first, other = await asyncio.gather(live(router), live(router))
        assert first == other and first is not other
        assert http.routes == [0]
        assert first.quality_status == QualityStatus.FRESH_PRIMARY
        assert first.source_code == "TENCENT_MINUTE_PRIMARY" and first.as_of == END
        assert [bar.close for bar in first.data] == [9.9, 10.1]
        assert first.data[-1].volume == 1000
        saved = router.snapshots.load_scoped(BARS, SYMBOL, "frequency=5|closed")
        assert saved.data == first.data
    finally:
        await router.aclose()


@pytest.mark.parametrize(("primary", "reason"), [
    ([PREVIOUS], "LATE_BAR"), ([PREVIOUS, NEXT], "MISSING_TARGET"), ([], "EMPTY_DATA"),
    ([TARGET, [TARGET[0], 8, 8, 8, 8, 15]], "SCHEMA_DRIFT"),
    (ProviderError("HTTP_429", "sensitive"), "HTTP_429"),
    (ProviderError("TIMEOUT", "sensitive"), "TIMEOUT"),
    (socket.gaierror(-2, "sensitive"), "DNS_ERROR"),
])
async def test_bad_or_delayed_primary_tries_exact_backup_without_splicing(tmp_path, primary, reason):
    router, http = routing(tmp_path, primary, [TARGET, NEXT])
    result = await live(router)
    assert http.routes == [0, 1]
    assert result.quality_status == QualityStatus.FRESH_FALLBACK
    assert result.source_code == "TENCENT_MINUTE_STANDBY" and result.source_family == "TENCENT"
    assert [bar.observed_at for bar in result.data] == [END]
    assert [attempt.error_type for attempt in result.attempts] == [reason, None]
    assert "sensitive" not in result.model_dump_json()
    assert QuoteWindow(result.data, result, expected=END).blocked is None
    await router.aclose()
    assert http.closed == 1


async def test_empty_or_delayed_instrument_cannot_open_either_circuit_or_poison_snapshot(tmp_path):
    router, http = routing(tmp_path, [TARGET], [PREVIOUS], [], [], [PREVIOUS], [TARGET], threshold=1)
    original = await live(router)
    for _ in range(2):
        rejected = await live(router)
        assert rejected.quality_status == QualityStatus.STALE_FALLBACK and rejected.as_of == END
        assert not QuoteWindow(rejected.data, rejected, expected=END)
        assert router.snapshots.load_scoped(BARS, SYMBOL, "frequency=5|closed").data == original.data
    assert (await live(router)).quality_status == QualityStatus.FRESH_PRIMARY
    assert http.routes == [0, 0, 1, 0, 1, 0]
    assert all(router.health.is_available(p, BARS) for p in router.providers)


async def test_breakers_are_independent_and_do_not_affect_ordinary_queries(tmp_path):
    failure = ProviderError("CONNECTION_ERROR", "sensitive")
    failure.__cause__ = socket.gaierror(-2, "sensitive")
    router, http = routing(tmp_path, failure, [TARGET], failure, [NEXT], threshold=1)
    first = await live(router)
    assert [a.error_type for a in first.attempts] == ["DNS_ERROR", None]
    assert [a.error_type for a in (await live(router)).attempts] == ["CIRCUIT_OPEN", "DNS_ERROR"]
    assert [a.error_type for a in (await live(router)).attempts] == ["CIRCUIT_OPEN", "CIRCUIT_OPEN"]
    ordinary = await router.fetch(BARS, SYMBOL, frequency=5, limit=320)
    assert ordinary.source_code == "TENCENT_MINUTE_PRICE"
    assert ordinary.as_of > END and http.routes == [0, 1, 1, 0]
    assert router.snapshots.load_scoped(BARS, SYMBOL, "frequency=5|closed").as_of == END
    assert "sensitive" not in str(router.health.list(router.providers))


async def test_preview_label_is_never_a_live_snapshot_and_targets_do_not_share_inflight(tmp_path):
    router, http = routing(tmp_path, [TARGET], [PREVIOUS], [PREVIOUS], [PREVIOUS])
    preview = await router.fetch(BARS, SYMBOL, frequency=5, limit=320)
    assert preview.as_of == END
    missing, available = await asyncio.gather(live(router), live(router, END - timedelta(minutes=5)))
    assert missing.quality_status == QualityStatus.UNAVAILABLE or missing.as_of < END
    assert [a.error_type for a in missing.attempts] == ["LATE_BAR", "LATE_BAR"]
    assert available.quality_status == QualityStatus.FRESH_PRIMARY
    assert available.as_of == END - timedelta(minutes=5)
    assert sorted(http.routes) == [0, 0, 0, 1]


async def test_local_queue_deadline_does_not_trip_remote_circuits(tmp_path):
    router, http = routing(tmp_path, threshold=1)
    router._family_locks[("TENCENT", BARS)] = asyncio.Semaphore(0)
    router.request_budget_seconds = 0.08
    result = await live(router)
    assert not http.routes
    assert [a.error_type for a in result.attempts] == ["LOCAL_QUEUE_TIMEOUT", "LOCAL_QUEUE_TIMEOUT"]
    assert all(router.health.is_available(p, BARS) for p in router.providers)


@pytest.mark.parametrize("override", [
    {"symbol": StockSymbol(market="SZ", code="000001")}, {"frequency_minutes": 1},
    {"observed_at": END.replace(tzinfo=None)}, {"volume": float("nan")}, {"open": 12},
])
async def test_never_admit_an_invalid_exact_bar_from_an_adapter(tmp_path, override):
    router, http = routing(tmp_path, [TARGET])
    wrong = TencentMinuteBarProvider.parse([TARGET], SYMBOL, 5)[0].model_copy(update=override)
    router.providers[1].fetch = AsyncMock(return_value=[wrong])
    result = await live(router)
    assert result.quality_status == QualityStatus.FRESH_FALLBACK
    assert http.routes == [1]


async def test_naive_required_close_is_rejected_before_network_and_health_updates(tmp_path):
    router, http = routing(tmp_path)
    with pytest.raises(ValueError, match="时区"):
        await live(router, END.replace(tzinfo=None))
    assert not http.routes


async def test_live_delay_wins_over_matching_cache_label_and_future_bar_is_never_a_receipt(tmp_path):
    router, _ = routing(tmp_path, [TARGET], [PREVIOUS, NEXT], [NEXT], [NEXT], [NEXT])
    await live(router)
    stale = await live(router)
    assert stale.quality_status == QualityStatus.STALE_FALLBACK and stale.as_of == END
    assert [a.latest_bar for a in stale.attempts] == [END - timedelta(minutes=5), None]
    assert "latest_bar" not in stale.model_dump_json()
    rejected = QuoteWindow(stale.data, stale, expected=END)
    assert not rejected and rejected.observed == END - timedelta(minutes=5)
    later = await live(router)
    assert all(a.latest_bar is None for a in later.attempts)
    assert not QuoteWindow(later.data, later, expected=END)


async def test_only_last_cancelled_waiter_stops_live_network_request(tmp_path):
    router, _ = routing(tmp_path, [TARGET])
    started, cancelled = asyncio.Event(), asyncio.Event()
    primary = router.providers[1]
    calls = 0

    async def wait_for_close(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    fetch = primary.fetch
    primary.fetch = wait_for_close
    first, second = asyncio.create_task(live(router)), asyncio.create_task(live(router))
    await asyncio.wait_for(started.wait(), 2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert not cancelled.is_set()
    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second
    assert cancelled.is_set() and calls == 1
    assert not router._minute_waiters and not router._inflight
    assert all(p.consecutive_failures == 0 for p in router.health.list(router.providers))
    assert router.snapshots.load_scoped(BARS, SYMBOL, "frequency=5|closed") is None
    primary.fetch = fetch
    assert (await live(router)).quality_status == QualityStatus.FRESH_PRIMARY


async def test_cancelling_one_account_does_not_abort_another_waiting_for_the_same_close(tmp_path):
    router, http = routing(tmp_path, [TARGET])
    started, release = asyncio.Event(), asyncio.Event()
    primary = router.providers[1]
    fetch = primary.fetch

    async def wait_for_close(*args, **kwargs):
        started.set()
        await release.wait()
        return await fetch(*args, **kwargs)

    primary.fetch = wait_for_close
    first, second = asyncio.create_task(live(router)), asyncio.create_task(live(router))
    await asyncio.wait_for(started.wait(), 2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert (await asyncio.wait_for(second, 2)).as_of == END
    assert not router._minute_waiters and http.routes == [0]


async def test_overlap_cannot_rewind_last_good_close_or_supply_a_future_snapshot(tmp_path):
    router, http = routing(tmp_path, [NEXT], [TARGET], [], [], [NEXT[:2] + [10.8, 11, 9, 16]])
    arrived, release = asyncio.Event(), asyncio.Event()
    primary = router.providers[1]
    fetch = primary.fetch

    async def overlap(*args, **kwargs):
        if kwargs["required_close"] == END:
            arrived.set()
            await release.wait()
        return await fetch(*args, **kwargs)

    primary.fetch = overlap
    earlier = asyncio.create_task(live(router))
    await asyncio.wait_for(arrived.wait(), 2)
    later = END + timedelta(minutes=5)
    assert (await live(router, later)).as_of == later
    release.set()
    assert (await asyncio.wait_for(earlier, 2)).as_of == END
    assert router.snapshots.load_scoped(BARS, SYMBOL, "frequency=5|closed").as_of == later
    assert (await live(router)).quality_status == QualityStatus.UNAVAILABLE
    assert (await live(router, later)).data[-1].close == 10.8
    saved = router.snapshots.load_scoped(BARS, SYMBOL, "frequency=5|closed")
    assert saved.as_of == later and saved.data[-1].close == 10.8
    assert http.routes == [0, 0, 0, 1, 0]
