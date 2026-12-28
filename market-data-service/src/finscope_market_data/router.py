from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from math import isfinite
from time import perf_counter
from typing import Any
from zoneinfo import ZoneInfo

from finscope_market_data.health import ProviderHealthRegistry
from finscope_market_data.models import (
    CapitalFlowData,
    DailyBar,
    DataCapability,
    DataEnvelope,
    FinancialStatementsData,
    MinutePriceBar,
    ProviderAttempt,
    QualityStatus,
    StockQuote,
    StockSymbol,
)
from finscope_market_data.providers.base import (
    MarketDataProvider,
    NoInstrumentData,
    ProviderError,
)
from finscope_market_data.snapshot_store import DAILY_HISTORY_LIMIT, SnapshotStore, snapshot_busy


class _MissingClose(NoInstrumentData):
    def __init__(self, reason: str, latest_bar: datetime | None):
        super().__init__(reason, "该证券暂无目标收线")
        self.latest_bar = latest_bar


class ProviderRouter:
    def __init__(
        self,
        providers: list[MarketDataProvider],
        snapshots: SnapshotStore,
        health: ProviderHealthRegistry,
        max_retries: int = 1,
        retry_delay_seconds: float = 0.15,
        daily_bar_retry_cooldown_seconds: int = 900,
        now_provider: Callable[[], datetime] | None = None,
        request_budget_seconds: float = 45,
        provider_timeout_seconds: float = 12,
    ) -> None:
        self.providers = providers
        self.snapshots = snapshots
        self.health = health
        self.max_retries = max_retries
        self.retry_delay_seconds = retry_delay_seconds
        self.daily_bar_retry_cooldown_seconds = daily_bar_retry_cooldown_seconds
        self._now_provider = now_provider or (lambda: datetime.now(UTC))
        self.request_budget_seconds = request_budget_seconds
        self.provider_timeout_seconds = provider_timeout_seconds
        self._family_locks: dict[tuple[str, DataCapability], asyncio.Semaphore] = {}
        self._daily_bar_locks: dict[str, asyncio.Lock] = {}
        self._snapshot_readers = asyncio.Semaphore(4)
        self._snapshot_writer = asyncio.Lock()
        self._saving: asyncio.Task[bool | None] | None = None
        self._inflight: dict[str, asyncio.Task] = {}
        self._minute_waiters: dict[asyncio.Task, int] = {}

    async def aclose(self) -> None:
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._saving is not None:
            await asyncio.gather(self._saving, return_exceptions=True)
        closed: set[int] = set()
        for provider in self.providers:
            close = getattr(provider, "aclose", None)
            if callable(close):
                await close()
                continue
            client = getattr(provider, "http", None)
            if client is None or not hasattr(client, "aclose") or id(client) in closed:
                continue
            closed.add(id(client))
            await client.aclose()

    async def fetch(
        self,
        capability: DataCapability,
        symbol: StockSymbol,
        *,
        provider_mode: bool = False,
        provider_family: str | None = None,
        **kwargs: Any,
    ) -> DataEnvelope[Any]:
        if capability is DataCapability.DAILY_BARS and not provider_mode:
            requested_limit = min(max(int(kwargs.pop("limit", 250)), 1), DAILY_HISTORY_LIMIT)
            force_refresh = bool(kwargs.pop("force_refresh", False))
            return await self._fetch_daily_bars(
                symbol,
                requested_limit=requested_limit,
                force_refresh=force_refresh,
                provider_family=provider_family,
                **kwargs,
            )
        if provider_mode:
            return await self._fetch_online(capability, symbol, provider_mode=True,
                                            provider_family=provider_family, **kwargs)
        key = "|".join((capability.value, symbol.cache_key, provider_family or "",
                        json.dumps(kwargs, sort_keys=True, default=str)))
        task = self._inflight.get(key)
        if task is None:
            def forget(done):
                # A replacement can start before the cancelled request unwinds.
                if self._inflight.get(key) is done:
                    del self._inflight[key]

            task = asyncio.create_task(self._fetch_online(capability, symbol,
                                                         provider_family=provider_family, **kwargs))
            self._inflight[key] = task
            task.add_done_callback(forget)
        if capability is not DataCapability.MINUTE_BARS or kwargs.get("required_close") is None:
            return (await asyncio.shield(task)).model_copy(deep=True)
        self._minute_waiters[task] = self._minute_waiters.get(task, 0) + 1
        try:
            return (await asyncio.shield(task)).model_copy(deep=True)
        finally:
            self._minute_waiters[task] -= 1
            if self._minute_waiters[task] == 0:
                del self._minute_waiters[task]
                if not task.done():
                    if self._inflight.get(key) is task:
                        del self._inflight[key]
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def _fetch_daily_bars(
        self,
        symbol: StockSymbol,
        *,
        requested_limit: int,
        force_refresh: bool,
        provider_family: str | None,
        **kwargs: Any,
    ) -> DataEnvelope[Any]:
        busy = False

        async def fresh():
            nonlocal busy
            try:
                async with self._snapshot_readers:
                    return await asyncio.to_thread(
                        self._fresh_daily_bar_snapshot, symbol, requested_limit, provider_family,
                        kwargs.get("include_current"),
                    )
            except sqlite3.OperationalError as error:
                if not snapshot_busy(error):
                    raise
                busy = True
                return None

        if not force_refresh:
            cached = await fresh()
            if cached is not None:
                return self._slice_daily_bars(cached, requested_limit)

        lock = self._daily_bar_locks.setdefault(symbol.cache_key, asyncio.Lock())
        async with lock:
            if not force_refresh and not busy:
                cached = await fresh()
                if cached is not None:
                    return self._slice_daily_bars(cached, requested_limit)
            limit = max(250, requested_limit)
            if not busy:
                include = kwargs.get("include_current")
                current = symbol.is_market_pulse_index if include is None else include
                now = self._now()
                target = now.astimezone(ZoneInfo("Asia/Shanghai")).date() if current else self._expected_daily_bar_date(now)
                try:
                    async with self._snapshot_readers:
                        window = await asyncio.to_thread(self.snapshots.daily_refresh_limit, symbol, target)
                    limit = max(limit, window)
                except sqlite3.OperationalError as error:
                    if not snapshot_busy(error):
                        raise
                    busy = True
            result = await self._fetch_online(
                DataCapability.DAILY_BARS,
                symbol,
                provider_family=provider_family,
                snapshot_unreadable=busy,
                limit=limit,
                **kwargs,
            )
            return self._slice_daily_bars(result, requested_limit)

    async def _fetch_online(
        self,
        capability: DataCapability,
        symbol: StockSymbol,
        *,
        provider_mode: bool = False,
        provider_family: str | None = None,
        snapshot_unreadable: bool = False,
        **kwargs: Any,
    ) -> DataEnvelope[Any]:
        minimum_history_count = int(kwargs.pop("minimum_history_count", 0))
        require_adjusted = kwargs.pop("require_adjusted", False)
        budget = min(self.request_budget_seconds, {
            DataCapability.QUOTE: 8, DataCapability.CAPITAL_FLOW: 12,
            DataCapability.MINUTE_BARS: 12, DataCapability.PROFILE: 15,
        }.get(capability, self.request_budget_seconds))
        clock = asyncio.get_running_loop().time
        deadline = clock() + budget
        scope = self._request_scope(capability, kwargs)
        target = kwargs.get("required_close") if capability is DataCapability.MINUTE_BARS else None
        closed = target is not None
        if closed and (not isinstance(target, datetime) or target.tzinfo is None):
            raise ValueError("目标收线须提供含时区的时间")
        supported = sorted(
            (
                provider
                for provider in self.providers
                if provider.supports(capability, symbol)
                and getattr(provider, "requires_minute_close", closed) == closed
                and (
                    provider_family is None
                    or provider.provider_family.upper() == provider_family.strip().upper()
                )
            ),
            key=lambda provider: self._priority(provider, capability),
        )
        candidates = supported[:1] if provider_mode else supported
        if not provider_mode and not closed:
            candidates = [provider for provider in candidates if self.health.is_available(provider, capability)]
        primary_code = supported[0].provider_code if supported else None
        attempts: list[ProviderAttempt] = []
        for index, provider in enumerate(candidates):
            provider_start = clock()
            if provider_start >= deadline:
                break
            if closed and not provider_mode and not self.health.is_available(provider, capability):
                attempts.append(ProviderAttempt(
                    provider_code=provider.provider_code, provider_family=provider.provider_family,
                    success=False, duration_ms=0, error_type="CIRCUIT_OPEN", error_message="此入口正在冷却",
                ))
                continue
            # All attempts and backoff share one slice. Unused time passes to subsequent providers.
            provider_deadline = provider_start + (deadline - provider_start) / (len(candidates) - index)
            started = perf_counter()
            retry_count = 0
            while True:
                try:
                    data = await self._call_provider(provider, capability, symbol, provider_deadline, kwargs)
                    if closed:
                        data = self._closed_minutes(data, symbol, target, int(kwargs.get("frequency", 5)))
                    if data is None or data == []:
                        raise ProviderError("EMPTY_DATA", "provider returned no data", True)
                    if capability is DataCapability.DAILY_BARS and require_adjusted and any(b.adjustment != "QFQ" for b in data):
                        raise ProviderError("ADJUSTMENT_MISMATCH", "研究补录需要完整的前复权行情", False)
                    if (capability is DataCapability.DAILY_BARS
                            and minimum_history_count > 0 and len(data) < minimum_history_count):
                        raise ProviderError("HISTORY_SHRINK", "provider returned shorter history", False)
                    if (
                        capability is DataCapability.CAPITAL_FLOW
                        and kwargs.get("require_minute")
                        and isinstance(data, CapitalFlowData)
                        and not data.minute_points
                    ):
                        raise ProviderError(
                            "MINUTE_DATA_UNAVAILABLE",
                            "provider returned no intraday capital flow",
                            False,
                        )
                    if isinstance(data, FinancialStatementsData):
                        if (data.report.period_end != kwargs.get("period_end")
                                or data.report.report_type != kwargs.get("report_type")
                                or data.report.scope != kwargs.get("scope", "CONSOLIDATED")):
                            raise ProviderError("REPORT_IDENTITY_MISMATCH", "财报报告期、类型或口径错配", False)
                    if not provider_mode:
                        self.health.record_success(provider, capability)
                    attempts.append(
                        ProviderAttempt(
                            provider_code=provider.provider_code,
                            provider_family=provider.provider_family,
                            success=True,
                            duration_ms=int((perf_counter() - started) * 1000),
                            retry_count=retry_count,
                        )
                    )
                    now = self._now()
                    is_primary = provider.provider_code == primary_code
                    provider_warnings = getattr(provider, "warnings_for", None)
                    warnings = provider_warnings(capability, symbol, data) if callable(provider_warnings) else []
                    if not is_primary:
                        warnings = ["首选数据源不可用，已自动使用备用数据源", *warnings]
                    quality = QualityStatus.FRESH_PRIMARY if is_primary else QualityStatus.FRESH_FALLBACK
                    if isinstance(data, FinancialStatementsData) and len([statement for statement in data.statements if statement.values]) < 3:
                        quality = QualityStatus.PARTIAL_FRESH
                    if capability is DataCapability.DAILY_BARS and any(not bar.is_complete for bar in data):
                        quality = QualityStatus.PARTIAL_FRESH
                    if isinstance(data, CapitalFlowData):
                        warnings = [*warnings, *data.warnings]
                        if not data.minute_points:
                            warnings.append("当前仅有日级资金流，分钟资金变化暂缺")
                            quality = QualityStatus.PARTIAL_FRESH
                    envelope = DataEnvelope[Any](
                        capability=capability,
                        symbol=symbol,
                        quality_status=quality,
                        source_code=provider.provider_code,
                        source_family=provider.provider_family,
                        as_of=self._as_of(data, now),
                        retrieved_at=now,
                        warnings=warnings,
                        attempts=attempts,
                        coverage_limit=(
                            int(kwargs["limit"])
                            if capability is DataCapability.DAILY_BARS and "limit" in kwargs
                            else None
                        ),
                        data=data,
                    )
                    if snapshot_unreadable:
                        envelope.warnings.append("本地快照库繁忙，无法核对历史长度，本次在线结果未覆盖原快照")
                    elif not provider_mode:
                        try:
                            await self._save_snapshot(envelope, scope, closed)
                        except (sqlite3.Error, OSError):
                            envelope.warnings.append("数据已获取，但本地快照保存失败")
                    return envelope
                except Exception as error:
                    if closed:
                        error = self._minute_error(error)
                    retryable = not isinstance(error, ProviderError) or error.retryable
                    retry_limit = min(self.max_retries, getattr(provider, "max_retries", self.max_retries))
                    delay = self.retry_delay_seconds * (retry_count + 1)
                    if (not provider_mode and retryable and retry_count < retry_limit
                            and clock() + delay < provider_deadline):
                        if delay:
                            await asyncio.sleep(delay)
                        if clock() < provider_deadline:
                            retry_count += 1
                            continue
                    local_timeout = closed and error.error_type in ("LOCAL_QUEUE_TIMEOUT", "REQUEST_BUDGET_EXCEEDED")
                    if not provider_mode and not local_timeout and not isinstance(error, NoInstrumentData):
                        self.health.record_failure(provider, capability, error)
                    attempts.append(
                        ProviderAttempt(
                            provider_code=provider.provider_code,
                            provider_family=provider.provider_family,
                            success=False,
                            duration_ms=int((perf_counter() - started) * 1000),
                            error_type=(error.error_type if isinstance(error, ProviderError) else "UNEXPECTED_ERROR"),
                            error_message=str(error),
                            latest_bar=error.latest_bar if isinstance(error, _MissingClose) else None,
                            retry_count=retry_count,
                        )
                    )
                    break

        stored = None
        if not provider_mode and not snapshot_unreadable:
            try:
                async with self._snapshot_readers:
                    if scope:
                        stored = await asyncio.to_thread(self.snapshots.load_scoped, capability, symbol, scope)
                    else:
                        stored = await asyncio.to_thread(self.snapshots.load, capability, symbol)
            except sqlite3.OperationalError as error:
                if not snapshot_busy(error):
                    raise
                snapshot_unreadable = True
        if stored is not None and provider_family is not None and stored.source_family != provider_family.upper():
            stored = None
        if closed and stored is not None and stored.as_of is not None and stored.as_of > target:
            stored = None
        now = self._now()
        if stored is not None and stored.data is not None:
            age = max(0, int((now - stored.retrieved_at).total_seconds()))
            reasons = "；".join(
                attempt.error_message or attempt.error_type or "unknown"
                for attempt in attempts
                if not attempt.success
            )
            warning = "在线数据源不可用，已返回最近一次成功快照"
            if reasons:
                warning += f"：{reasons}"
            return stored.model_copy(
                update={
                    "quality_status": QualityStatus.STALE_FALLBACK,
                    "retrieved_at": now,
                    "stale_age_seconds": age,
                    "warnings": [*stored.warnings, warning],
                    "attempts": attempts,
                }
            )

        warning = (
            "没有健康且支持该能力的数据源，且不存在历史快照"
            if not candidates
            else "在线数据源均不可用，且不存在历史快照"
        )
        if snapshot_unreadable:
            warning = "在线行情不可用，本地快照库繁忙，暂时无法核对历史快照"
        return DataEnvelope[Any](
            capability=capability,
            symbol=symbol,
            quality_status=QualityStatus.UNAVAILABLE,
            retrieved_at=now,
            warnings=[warning],
            attempts=attempts,
            data=None,
        )

    async def _save_snapshot(self, envelope: DataEnvelope[Any], scope: str, closed: bool) -> None:
        # One SQLite writer per router. Bound the queue wait to one SQLite busy timeout.
        async with asyncio.timeout(5):
            await self._snapshot_writer.acquire()
        if scope:
            work = asyncio.to_thread(self.snapshots.save_scoped, envelope, scope, keep_newest=closed)
        else:
            work = asyncio.to_thread(self.snapshots.save, envelope)
        self._saving = asyncio.create_task(work)
        self._saving.add_done_callback(self._snapshot_saved)
        # A cancelled request cannot interrupt sqlite3.commit. Keep the slot until it finishes.
        saved = await asyncio.shield(self._saving)
        if saved is False and envelope.capability is DataCapability.DAILY_BARS:
            envelope.warnings.append("在线日线未完整覆盖已存交易日或原有复权、成交额数据，已保留原快照")

    def _snapshot_saved(self, task: asyncio.Task[bool | None]) -> None:
        self._saving = None
        self._snapshot_writer.release()
        if not task.cancelled():
            task.exception()  # Also retrieve failures when the requester has disconnected.

    async def _call_provider(self, provider, capability, symbol, deadline, kwargs):
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise ProviderError("REQUEST_BUDGET_EXCEEDED", "本次请求分给当前数据源的时间已耗尽", False)
        entered = False

        async def call():
            nonlocal entered
            gate = self._family_locks.setdefault((provider.provider_family, capability), asyncio.Semaphore(2))
            async with gate:
                entered = True
                return await provider.fetch(capability, symbol, **kwargs)
        timeout = min(remaining, getattr(provider, "timeout_seconds", self.provider_timeout_seconds))
        try:
            return await asyncio.wait_for(call(), timeout)
        except TimeoutError as error:
            if not entered and kwargs.get("required_close") is not None:
                raise ProviderError("LOCAL_QUEUE_TIMEOUT", "本地行情请求排队超时", False) from error
            raise ProviderError("TIMEOUT", "数据源超过本次调用时间预算", True) from error

    @staticmethod
    def _closed_minutes(data, symbol, target, frequency):
        """Verify before recording success or writing a snapshot. Never splice routes."""
        if not data:
            raise NoInstrumentData("EMPTY_DATA", "该证券暂无分钟线")
        bars = {}
        for bar in data:
            if (not isinstance(bar, MinutePriceBar) or bar.symbol != symbol or bar.frequency_minutes != frequency
                    or bar.observed_at.tzinfo is None):
                raise ProviderError("BAR_IDENTITY_MISMATCH", "分钟线证券、周期或时间错配", False)
            if bar.observed_at > target:
                continue
            if (not all(isfinite(x) for x in (bar.open, bar.high, bar.low, bar.close, bar.volume))
                    or not 0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
                    or bar.volume < 0 or bar.observed_at in bars):
                raise ProviderError("SCHEMA_DRIFT", "分钟线价格、成交量或时间重复异常", False)
            bars[bar.observed_at] = bar
        if target not in bars:
            reason = "LATE_BAR" if all(bar.observed_at < target for bar in data) else "MISSING_TARGET"
            raise _MissingClose(reason, max(bars, default=None))
        return [bars[at] for at in sorted(bars)]

    @staticmethod
    def _minute_error(error):
        """Only store bounded causes, never request URLs or exception bodies."""
        if isinstance(error, NoInstrumentData):
            return error
        cause = error
        for _ in range(10):
            if isinstance(cause, socket.gaierror):
                return ProviderError("DNS_ERROR", "行情域名解析失败")
            cause = cause.__cause__ or cause.__context__
            if cause is None:
                break
        if isinstance(error, ProviderError):
            return ProviderError(error.error_type, "分钟行情入口请求失败", error.retryable)
        return ProviderError("UNEXPECTED_ERROR", "分钟行情入口响应异常", False)

    @staticmethod
    def _request_scope(capability, kwargs):
        if capability is DataCapability.FINANCIAL_STATEMENTS:
            return "|".join(str(kwargs.get(key, default)) for key,default in
                            (("period_end", ""),("report_type", ""),("scope", "CONSOLIDATED")))
        if capability is DataCapability.MINUTE_BARS:
            scope = "frequency=" + str(kwargs.get("frequency", 5))
            return scope + "|closed" if kwargs.get("required_close") is not None else scope
        if capability is DataCapability.CORPORATE_ACTIONS:
            return "|".join(str(kwargs.get(key, "")) for key in ("from_date", "to_date"))
        return ""

    def _fresh_daily_bar_snapshot(
        self,
        symbol: StockSymbol,
        requested_limit: int,
        provider_family: str | None = None,
        include_current: bool | None = None,
    ) -> DataEnvelope[Any] | None:
        stored = self.snapshots.load(DataCapability.DAILY_BARS, symbol)
        if stored is None or not isinstance(stored.data, list) or not stored.data:
            return None
        if provider_family is not None and stored.source_family != provider_family.upper():
            return None
        if len(stored.data) < requested_limit and (stored.coverage_limit or 0) < requested_limit:
            return None
        now = self._now()
        age_seconds = max(0, int((now - stored.retrieved_at).total_seconds()))
        if any(not bar.is_complete for bar in stored.data):
            allowed = symbol.is_market_pulse_index if include_current is None else include_current
            local = now.astimezone(ZoneInfo("Asia/Shanghai"))
            if (not allowed or local.hour * 60 + local.minute >= 15 * 60 + 15 or age_seconds > 60
                    or max(bar.trade_date for bar in stored.data) != local.date().isoformat()):
                return None
        try:
            latest_trade_date = max(date.fromisoformat(item.trade_date) for item in stored.data)
        except (AttributeError, TypeError, ValueError):
            return None
        expected_trade_date = self._expected_daily_bar_date(now)
        if latest_trade_date >= expected_trade_date:
            return stored
        refresh_boundary = datetime.combine(
            expected_trade_date,
            time(hour=15, minute=15),
            tzinfo=ZoneInfo("Asia/Shanghai"),
        )
        if (
            stored.retrieved_at >= refresh_boundary
            and age_seconds <= self.daily_bar_retry_cooldown_seconds
        ):
            return stored
        return None

    @staticmethod
    def _slice_daily_bars(envelope: DataEnvelope[Any], limit: int) -> DataEnvelope[Any]:
        if not isinstance(envelope.data, list):
            return envelope
        return envelope.model_copy(update={"data": envelope.data[-limit:]})

    def _now(self) -> datetime:
        value = self._now_provider()
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

    @staticmethod
    def _expected_daily_bar_date(now: datetime) -> date:
        local = now.astimezone(ZoneInfo("Asia/Shanghai"))
        expected = local.date()
        if local.weekday() >= 5 or local.time() < time(hour=15, minute=15):
            expected -= timedelta(days=1)
        while expected.weekday() >= 5:
            expected -= timedelta(days=1)
        return expected

    @staticmethod
    def _priority(provider: MarketDataProvider, capability: DataCapability) -> int:
        resolver = getattr(provider, "priority_for", None)
        return resolver(capability) if callable(resolver) else provider.priority

    @staticmethod
    def _as_of(data: Any, fallback: datetime) -> datetime:
        if isinstance(data, StockQuote):
            return data.observed_at
        if isinstance(data, CapitalFlowData):
            points = data.minute_points + data.daily_points
            return max((point.observed_at for point in points), default=fallback)
        if isinstance(data, FinancialStatementsData):
            return data.report.published_at or fallback
        if isinstance(data, list) and data and all(isinstance(item, MinutePriceBar) for item in data):
            return max(item.observed_at for item in data)
        if isinstance(data, list) and data and all(isinstance(item, DailyBar) for item in data):
            last_trade_date = max(date.fromisoformat(item.trade_date) for item in data)
            close_time = datetime.combine(last_trade_date, time(hour=15), tzinfo=ZoneInfo("Asia/Shanghai"))
            return min(close_time, fallback) if any(not bar.is_complete for bar in data) else close_time
        return fallback
