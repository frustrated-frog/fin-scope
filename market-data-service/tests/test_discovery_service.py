from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from threading import get_ident
from unittest.mock import Mock

import pytest

from finscope_market_data.discovery.schemas import (
    DiscoveryCandidate,
    DiscoveryRequest,
    DiscoverySector,
)
from finscope_market_data.discovery.service import (
    DiscoveryBarsSnapshot,
    StockDiscoveryService,
    _forecast,
)
from finscope_market_data.discovery.constituents import (
    ConstituentBatch,
    ConstituentSnapshotStore,
)
from finscope_market_data.models import DailyBar, StockSymbol
from finscope_market_data.forecast.joint_snapshot import JointSnapshotStore
from finscope_market_data.forecast.panel import PanelArtifactStore
from finscope_market_data.forecast.peer_context import research_context
from finscope_market_data.snapshot_store import SnapshotStore


class FakeProvider:
    source_code = "FAKE_HOT_SECTORS"
    source_family = "TONGHUASHUN"

    def sectors(self, limit: int):
        return [
            DiscoverySector(
                code="BK0001",
                name="先进制造",
                category="INDUSTRY",
                source_code=self.source_code,
                source_family=self.source_family,
                source_rank=1,
                main_net_inflow=1000,
                retrieved_at=datetime.now().isoformat(),
            )
        ]

    def constituents(self, sector: DiscoverySector):
        return [("000001", "SZ", "优质制造"), ("000002", "SZ", "*ST样本")]


class BrokenProvider(FakeProvider):
    def sectors(self, limit: int):
        raise RuntimeError("upstream unavailable")


class FlakyProvider(FakeProvider):
    def __init__(self) -> None:
        self.calls = 0

    def sectors(self, limit: int):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("temporary disconnect")
        return super().sectors(limit)


class BrokenSecondaryProvider(BrokenProvider):
    source_code = "SECONDARY_HOT_SECTORS"
    source_family = "TONGHUASHUN"


class BrokenConstituentProvider(FakeProvider):
    def constituents(self, sector: DiscoverySector):
        raise RuntimeError("constituent contract drift")


class ForeignRankingProvider(FakeProvider):
    source_family = "EASTMONEY"


class BatchConstituentProvider:
    def __init__(self, source_family: str, quality_status: str, values):
        self.source_family = source_family
        self.quality_status = quality_status
        self.values = tuple(values)

    def constituents(self, sector: DiscoverySector):
        expected = max(1, sector.expected_constituent_count)
        return ConstituentBatch(
            sector_code=sector.code,
            sector_name=sector.name,
            source_family=self.source_family,
            values=self.values,
            expected_count=expected,
            retrieved_count=len(self.values),
            quality_status=self.quality_status,
            coverage=min(1.0, len(self.values) / expected),
            retrieved_at="2026-08-17T15:30:00",
            warning="部分成分" if self.quality_status == "PARTIAL" else "",
        )


class ClosingConstituentProvider(BatchConstituentProvider):
    def __init__(self, raises: bool = False) -> None:
        super().__init__("TONGHUASHUN", "PARTIAL", [])
        self.raises = raises
        self.closed = False

    def close(self) -> None:
        self.closed = True
        if self.raises:
            raise RuntimeError("close failed")


class ScopeProvider(FakeProvider):
    def constituents(self, sector: DiscoverySector):
        return [
            ("600584", "SH", "长电科技"),
            ("688380", "SH", "中微半导"),
            ("920012", "BJ", "创达新材"),
        ]


class FakeMarket:
    async def bars(self, market: str, code: str):
        symbol = StockSymbol(market=market, code=code)
        start = date(2023, 1, 1)
        return [
            DailyBar(
                symbol=symbol,
                trade_date=(start + timedelta(days=index)).isoformat(),
                open=10 + index * 0.01,
                high=10.3 + index * 0.01,
                low=9.8 + index * 0.01,
                close=10.1 + index * 0.01,
                volume=1_000_000,
                amount=10_000_000,
                adjustment="QFQ",
            )
            for index in range(800)
        ]


class RecordingMarket(FakeMarket):
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def bars(self, market: str, code: str):
        self.calls.append((market, code))
        return await super().bars(market, code)


@pytest.mark.asyncio
async def test_universe_rejects_non_tonghuashun_ranking_authority() -> None:
    service = StockDiscoveryService(
        providers=[ForeignRankingProvider()],
        market=FakeMarket(),
        provider_attempts=1,
    )

    with pytest.raises(RuntimeError, match="同花顺"):
        await service._universe(5)


@pytest.mark.asyncio
async def test_partial_tonghuashun_members_require_complete_supplement() -> None:
    sector_provider = FakeProvider()
    direct = BatchConstituentProvider(
        "TONGHUASHUN", "PARTIAL", [("000001", "SZ", "样本一")]
    )
    supplement = BatchConstituentProvider(
        "EASTMONEY",
        "COMPLETE",
        [("000001", "SZ", "样本一"), ("000002", "SZ", "样本二")],
    )
    service = StockDiscoveryService(
        providers=[sector_provider],
        constituent_providers=[direct, supplement],
        market=FakeMarket(),
        provider_attempts=1,
    )

    universe = await service._universe(5)

    assert len(universe.members) == 2
    assert universe.sectors[0].constituent_quality_status == "SUPPLEMENTED_COMPLETE"
    assert universe.sectors[0].constituent_source_family == "EASTMONEY"
    assert any("部分成分" in item for item in universe.warnings)


@pytest.mark.asyncio
async def test_online_supplement_is_preferred_over_complete_snapshot(tmp_path) -> None:
    sector_provider = FakeProvider()
    sector = sector_provider.sectors(1)[0]
    snapshot_path = tmp_path / "constituents.json"
    ConstituentSnapshotStore(snapshot_path).save(
        sector,
        BatchConstituentProvider(
            "TONGHUASHUN",
            "COMPLETE",
            [("600000", "SH", "旧快照")],
        ).constituents(sector),
    )
    direct = BatchConstituentProvider(
        "TONGHUASHUN", "PARTIAL", [("000001", "SZ", "样本一")]
    )
    supplement = BatchConstituentProvider(
        "EASTMONEY",
        "COMPLETE",
        [("000001", "SZ", "样本一"), ("000002", "SZ", "样本二")],
    )
    service = StockDiscoveryService(
        providers=[sector_provider],
        constituent_providers=[direct, supplement],
        constituent_snapshot_path=snapshot_path,
        market=FakeMarket(),
        provider_attempts=1,
    )

    universe = await service._universe(5)

    assert universe.sectors[0].constituent_source_family == "EASTMONEY"
    assert set(universe.members) == {"000001", "000002"}


def test_close_continues_after_one_constituent_provider_fails() -> None:
    first = ClosingConstituentProvider(raises=True)
    second = ClosingConstituentProvider()
    service = StockDiscoveryService(
        providers=[FakeProvider()],
        constituent_providers=[first, second],
        market=FakeMarket(),
    )

    service.close()

    assert first.closed is True
    assert second.closed is True


@pytest.mark.asyncio
async def test_star_and_beijing_members_never_request_market_data() -> None:
    market = RecordingMarket()
    service = StockDiscoveryService(
        providers=[ScopeProvider()],
        market=market,
        provider_attempts=1,
    )

    report = await service.discover(DiscoveryRequest(budget=6000))

    assert [item.code for item in report.candidates] == ["600584"]
    assert market.calls == [("SH", "000300"), ("SH", "600584")]
    assert report.funnel.raw_constituent_count == 3
    assert report.funnel.scope_excluded_count == 2
    assert report.funnel.star_market_excluded_count == 1
    assert report.funnel.beijing_market_excluded_count == 1


@pytest.mark.asyncio
async def test_busy_training_pool_falls_back_without_loading_or_caching_a_joint_model(tmp_path, monkeypatch):
    store = Mock(spec=SnapshotStore)
    busy = sqlite3.OperationalError("busy")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    store.daily_bar_symbols.side_effect = [busy, busy, busy, []]
    joint = JointSnapshotStore(tmp_path / "model.json")
    load = Mock(wraps=joint.load)
    monkeypatch.setattr(joint, "load", load)
    monkeypatch.setattr("finscope_market_data.forecast.training_universe.sleep", lambda _: None)
    loop_thread = get_ident()
    peers = []

    def context(*args, **kwargs):
        peers.append((kwargs["store"], get_ident()))
        return research_context(*args, **kwargs)

    monkeypatch.setattr("finscope_market_data.discovery.service.research_context", context)
    service = StockDiscoveryService([FakeProvider()], FakeMarket(), joint_store=joint, training_store=store)
    request = DiscoveryRequest()
    report = await service.discover(request)
    assert report.discovery_audit["training_pool_status"] == "BUSY"
    assert any("跳过联合训练" in message for message in report.warnings)
    assert report.joint_training is None and not joint.path.exists()
    assert not service._completed_discoveries
    assert report.funnel.deep_review_count == 1
    assert report.candidates[0].lightweight_rank == 1
    assert store.daily_bar_symbols.call_count == 3
    load.assert_not_called()

    recovered = await service.discover(request)
    assert "training_pool_status" not in recovered.discovery_audit
    assert service._completed_discoveries
    assert [peer for peer, _ in peers] == [None, store]
    assert all(thread != loop_thread for _, thread in peers)
    load.assert_called_once()
    assert await service.discover(request) == recovered
    assert store.daily_bar_symbols.call_count == 4


@pytest.mark.asyncio
async def test_market_context_failure_degrades_without_stopping_discovery() -> None:
    class ContextFailureMarket(FakeMarket):
        async def bars(self, market: str, code: str):
            if code == "000300":
                raise RuntimeError("index unavailable")
            return await super().bars(market, code)

    service = StockDiscoveryService(
        providers=[FakeProvider()],
        market=ContextFailureMarket(),
        forecast_builder=lambda candidate, bars, request: {
            "qualified": False,
            "conclusion": "NO_CLEAR_ADVANTAGE",
            "calibrated_probability": 0.5,
            "probability_lower_bound": 0.4,
            "brier_skill_score": 0,
            "locked_accuracy": 0.5,
            "locked_log_loss": 0.7,
            "risk_adjusted_return": 0,
            "max_drawdown": -0.1,
            "stability_score": 0.5,
            "health_status": "DEGRADED",
            "evidence": [],
            "risks": [],
        },
    )

    report = await service.discover(DiscoveryRequest())

    assert report.candidates
    assert any("沪深300" in item and "降级" in item for item in report.warnings)


@pytest.mark.asyncio
async def test_discovery_publishes_bounded_panel_artifact_from_cached_histories(
    tmp_path,
) -> None:
    store = PanelArtifactStore(tmp_path / "quant")
    service = StockDiscoveryService(
        providers=[FakeProvider()],
        market=FakeMarket(),
        panel_store=store,
    )
    base = await FakeMarket().bars("SH", "600000")
    histories = {
        f"{600000 + index}": [
            item.model_copy(update={
                "symbol": StockSymbol(market="SH", code=f"{600000 + index}")
            })
            for item in base
        ]
        for index in range(20)
    }
    warnings: list[str] = []

    artifact = service._train_panel_artifact(histories, 5, warnings)

    assert artifact is not None
    assert artifact.universe_size == 20
    assert store.load(5) is not None
    assert warnings == []


class ShortHistoryMarket:
    async def bars(self, market: str, code: str):
        symbol = StockSymbol(market=market, code=code)
        return [
            DailyBar(
                symbol=symbol,
                trade_date="2026-08-14",
                open=10,
                high=10.2,
                low=9.8,
                close=10,
                volume=100_000,
                amount=1_000_000,
                adjustment="QFQ",
            )
        ]


class EmptyMarket:
    async def bars(self, market: str, code: str):
        return []


class StaleMarket(FakeMarket):
    async def bars(self, market: str, code: str):
        bars = await super().bars(market, code)
        return DiscoveryBarsSnapshot(
            bars=bars,
            quality_status="STALE_FALLBACK",
            stale_age_seconds=5 * 24 * 60 * 60,
            warnings=("在线源失败，命中旧快照",),
        )


@pytest.mark.asyncio
async def test_universe_retries_the_same_provider_before_switching_source() -> None:
    provider = FlakyProvider()
    service = StockDiscoveryService(
        providers=[provider],
        market=FakeMarket(),
        provider_attempts=2,
        provider_retry_delay_seconds=0,
    )

    universe = await service._universe(5)

    assert provider.calls == 2
    assert universe.provider.source_family == "TONGHUASHUN"
    assert len(universe.sectors) == 1
    assert len(universe.members) == 2
    assert any("第1/2次" in warning for warning in universe.warnings)


@pytest.mark.asyncio
async def test_universe_failure_reports_each_provider_and_attempt() -> None:
    service = StockDiscoveryService(
        providers=[BrokenProvider(), BrokenSecondaryProvider()],
        market=FakeMarket(),
        provider_attempts=2,
        provider_retry_delay_seconds=0,
    )

    with pytest.raises(RuntimeError) as captured:
        await service._universe(5)

    message = str(captured.value)
    assert "TONGHUASHUN[2/2]" in message
    assert "upstream unavailable" in message


@pytest.mark.asyncio
async def test_service_falls_back_and_rejects_st_candidate() -> None:
    service = StockDiscoveryService(
        providers=[BrokenProvider(), FakeProvider()],
        market=FakeMarket(),
        forecast_builder=lambda candidate, bars, request: {
            "qualified": True,
            "conclusion": "ROBUST",
            "calibrated_probability": 0.64,
            "probability_lower_bound": 0.55,
            "brier_skill_score": 0.1,
            "locked_accuracy": 0.58,
            "locked_log_loss": 0.64,
            "risk_adjusted_return": 0.45,
            "max_drawdown": -0.12,
            "stability_score": 0.8,
            "health_status": "HEALTHY",
        },
    )

    report = await service.discover(DiscoveryRequest(budget=6000))

    assert report.source_family == "TONGHUASHUN"
    assert report.funnel.constituent_count == 2
    assert report.funnel.admitted_count == 1
    assert report.final_candidates[0].code == "000001"
    rejected = next(item for item in report.candidates if item.code == "000002")
    assert "SPECIAL_TREATMENT" in rejected.rejection_reasons
    assert any("upstream unavailable" in warning for warning in report.warnings)


@pytest.mark.asyncio
async def test_service_falls_back_when_primary_sector_members_are_unavailable() -> None:
    service = StockDiscoveryService(
        providers=[BrokenConstituentProvider(), FakeProvider()],
        market=FakeMarket(),
        forecast_builder=lambda candidate, bars, request: {
            "qualified": True,
            "conclusion": "ROBUST",
            "calibrated_probability": 0.64,
            "probability_lower_bound": 0.55,
            "brier_skill_score": 0.1,
            "locked_accuracy": 0.58,
            "locked_log_loss": 0.64,
            "risk_adjusted_return": 0.45,
            "max_drawdown": -0.12,
            "stability_score": 0.8,
            "health_status": "HEALTHY",
        },
    )

    report = await service.discover(DiscoveryRequest(budget=6000))

    assert report.source_family == "TONGHUASHUN"
    assert report.funnel.constituent_count == 2
    assert any("constituent contract drift" in warning for warning in report.warnings)


@pytest.mark.asyncio
async def test_service_uses_last_successful_universe_snapshot_when_sources_are_down(
    tmp_path,
) -> None:
    snapshot = tmp_path / "stock-discovery-universe.json"
    builder = lambda candidate, bars, request: {
        "qualified": False,
        "conclusion": "NO_CLEAR_ADVANTAGE",
        "calibrated_probability": 0.5,
        "probability_lower_bound": 0.4,
        "brier_skill_score": 0,
        "locked_accuracy": 0.5,
        "locked_log_loss": 0.7,
        "risk_adjusted_return": 0,
        "max_drawdown": -0.1,
        "stability_score": 0.5,
        "health_status": "DEGRADED",
    }
    await StockDiscoveryService(
        providers=[FakeProvider()],
        market=FakeMarket(),
        forecast_builder=builder,
        universe_snapshot_path=snapshot,
    ).discover(DiscoveryRequest(budget=6000))

    report = await StockDiscoveryService(
        providers=[BrokenProvider()],
        market=FakeMarket(),
        forecast_builder=builder,
        universe_snapshot_path=snapshot,
    ).discover(DiscoveryRequest(budget=6000))

    assert report.source_family == "TONGHUASHUN"
    assert report.funnel.constituent_count == 2
    assert any("同花顺热门板块快照" in warning for warning in report.warnings)


@pytest.mark.asyncio
async def test_service_rejects_expired_universe_snapshot(tmp_path) -> None:
    snapshot = tmp_path / "stock-discovery-universe.json"
    first = StockDiscoveryService(
        providers=[FakeProvider()],
        market=FakeMarket(),
        universe_snapshot_path=snapshot,
    )
    await first._universe(5)
    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    payload["snapshot_at"] = (datetime.now() - timedelta(days=5)).isoformat()
    snapshot.write_text(json.dumps(payload), encoding="utf-8")

    service = StockDiscoveryService(
        providers=[BrokenProvider()],
        market=FakeMarket(),
        universe_snapshot_path=snapshot,
    )

    with pytest.raises(RuntimeError, match="同花顺热门板块"):
        await service._universe(5)


@pytest.mark.asyncio
async def test_service_never_uses_bars_after_requested_business_date() -> None:
    service = StockDiscoveryService(
        providers=[FakeProvider()],
        market=FakeMarket(),
        forecast_builder=lambda candidate, bars, request: {
            "qualified": False,
            "conclusion": "NO_CLEAR_ADVANTAGE",
            "calibrated_probability": 0.5,
            "probability_lower_bound": 0.4,
            "brier_skill_score": 0,
            "locked_accuracy": 0.5,
            "locked_log_loss": 0.7,
            "risk_adjusted_return": 0,
            "max_drawdown": -0.1,
            "stability_score": 0.5,
            "health_status": "DEGRADED",
        },
    )

    report = await service.discover(
        DiscoveryRequest(business_date="2025-02-28", budget=6000)
    )

    assert report.as_of_date == "2025-02-28"
    assert report.funnel.admitted_count == 1


@pytest.mark.asyncio
async def test_short_history_is_rejected_without_aborting_the_batch() -> None:
    service = StockDiscoveryService(
        providers=[FakeProvider()],
        market=ShortHistoryMarket(),
    )

    report = await service.discover(
        DiscoveryRequest(business_date="2026-08-14", budget=6000)
    )

    candidate = next(item for item in report.candidates if item.code == "000001")
    assert candidate.admitted is False
    assert candidate.factors == {}
    assert "INSUFFICIENT_QFQ_HISTORY" in candidate.rejection_reasons
    assert report.funnel.final_count == 0


@pytest.mark.asyncio
async def test_empty_market_data_is_rejected_instead_of_faking_a_low_price() -> None:
    service = StockDiscoveryService(
        providers=[FakeProvider()],
        market=EmptyMarket(),
    )

    report = await service.discover(
        DiscoveryRequest(business_date="2026-08-14", budget=6000)
    )

    candidate = next(item for item in report.candidates if item.code == "000001")
    assert candidate.admitted is False
    assert candidate.budget_eligible is False
    assert "MARKET_DATA_UNAVAILABLE" in candidate.rejection_reasons
    assert report.funnel.admitted_count == 0


@pytest.mark.asyncio
async def test_excessively_stale_snapshot_is_rejected_and_traced() -> None:
    service = StockDiscoveryService(
        providers=[FakeProvider()],
        market=StaleMarket(),
    )

    report = await service.discover(DiscoveryRequest(budget=6000))

    candidate = next(item for item in report.candidates if item.code == "000001")
    assert candidate.admitted is False
    assert "STALE_MARKET_DATA" in candidate.rejection_reasons
    assert any("在线源失败" in warning for warning in report.warnings)


@pytest.mark.parametrize("decision", ["DOWN", "ABSTAIN"])
def test_deep_forecast_rejects_non_up_decisions(monkeypatch, decision: str) -> None:
    class Value:
        status = "ROBUST"
        up_probability = 0.72
        probability_interval = None
        performance = None
        parameter_stability = None
        warnings = []
        decision_reason = "当前方向不满足上涨门禁"

        class Qualification:
            status = "QUALIFIED"

            class LockedTest:
                calibrated_metrics = None

            locked_test = LockedTest()

        qualification = Qualification()

        def __init__(self, current_decision: str):
            self.decision = current_decision

        def model_dump(self, **kwargs):
            return {"decision": self.decision}

    monkeypatch.setattr(
        "finscope_market_data.discovery.service.build_forecast",
        lambda *args, **kwargs: Value(decision),
    )
    candidate = DiscoveryCandidate(
        code="000001",
        market="SZ",
        name="样本",
        price=10,
        lot_cost=1005,
        budget_eligible=True,
        admitted=True,
    )

    result = _forecast(candidate, [], DiscoveryRequest())

    assert result["qualified"] is False
    assert result["health_status"] == "DEGRADED"


def test_deep_forecast_rejects_up_signal_without_cost_adjusted_advantage(
    monkeypatch,
) -> None:
    class Summary:
        sharpe_ratio = 0.2
        max_drawdown = -0.1

    class Benchmark:
        sharpe_ratio = 0.3

    class Performance:
        strategy = Summary()
        benchmark = Benchmark()
        excess_return = -0.01

    class Qualification:
        status = "QUALIFIED"

        class LockedTest:
            calibrated_metrics = None

        locked_test = LockedTest()

    class Value:
        status = "CONDITIONAL"
        decision = "UP"
        up_probability = 0.65
        probability_interval = None
        performance = Performance()
        parameter_stability = None
        warnings = []
        decision_reason = "概率向上但成本后没有相对优势"
        qualification = Qualification()

        def model_dump(self, **kwargs):
            return {"decision": self.decision}

    monkeypatch.setattr(
        "finscope_market_data.discovery.service.build_forecast",
        lambda *args, **kwargs: Value(),
    )
    candidate = DiscoveryCandidate(
        code="000001",
        market="SZ",
        name="样本",
        price=10,
        lot_cost=1005,
        budget_eligible=True,
        admitted=True,
    )

    result = _forecast(candidate, [], DiscoveryRequest())

    assert result["qualified"] is False
    assert result["health_status"] == "DEGRADED"


def test_deep_forecast_reuses_shared_backtest_audit_summary(monkeypatch) -> None:
    class Audit:
        status = "PASS"
        entry_date_agreement_rate = 1.0
        return_delta = 0.0002

    class Value:
        status = "NO_CLEAR_EDGE"
        decision = "ABSTAIN"
        up_probability = 0.55
        probability_interval = None
        performance = None
        parameter_stability = None
        backtest_audit = Audit()
        warnings = []
        decision_reason = "样本外优势不足"
        qualification = None

        def model_dump(self, **kwargs):
            return {"backtestAudit": {"status": "PASS"}}

    monkeypatch.setattr(
        "finscope_market_data.discovery.service.build_forecast",
        lambda *args, **kwargs: Value(),
    )
    candidate = DiscoveryCandidate(
        code="000001",
        market="SZ",
        name="样本",
        price=10,
        lot_cost=1005,
        budget_eligible=True,
        admitted=True,
    )

    result = _forecast(candidate, [], DiscoveryRequest())

    assert result["backtest_audit_status"] == "PASS"
    assert result["backtest_entry_date_agreement_rate"] == 1.0
    assert result["backtest_return_delta"] == 0.0002


@pytest.mark.asyncio
async def test_panel_training_leaves_event_loop_responsive(monkeypatch):
    import asyncio
    from threading import Event
    from time import monotonic

    entered, release = Event(), Event()
    service = StockDiscoveryService(providers=[FakeProvider()], market=FakeMarket(),
                                    forecast_builder=lambda *args: {})

    def training(*args):
        entered.set()
        release.wait(3)
        return None

    monkeypatch.setattr(service, "_train_panel_artifact", training)
    started = monotonic()
    task = asyncio.create_task(service.discover(DiscoveryRequest()))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert monotonic() - started < 1.5
    finally:
        release.set()
        await task


@pytest.mark.asyncio
async def test_hung_hot_sector_provider_falls_back_to_existing_snapshot(tmp_path):
    import time
    snapshot = tmp_path / 'universe.json'
    first = StockDiscoveryService(providers=[FakeProvider()], market=FakeMarket(),
                                  universe_snapshot_path=snapshot)
    await first._universe(5)
    class SlowProvider(FakeProvider):
        def sectors(self, limit):
            time.sleep(.1)
            return super().sectors(limit)
    service = StockDiscoveryService(providers=[SlowProvider()], market=FakeMarket(),
        universe_snapshot_path=snapshot, provider_attempts=1, provider_timeout_seconds=.01)
    result = await service._universe(5)
    assert result.members
    assert any('失败' in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_independent_event_pool_survives_hot_sector_failure_and_audits_rejections():
    class Events:
        def scan(self, day, limit):
            return {'status': 'PARTIAL', 'as_of_date': day, 'warnings': [], 'members': [
                {'code': '605058', 'name': '澳弘电子', 'industry': '元件', 'sources': ['LIMIT_UP']},
                {'code': '688001', 'name': '权限外', 'industry': '元件', 'sources': ['LIMIT_UP']},
            ]}
    service = StockDiscoveryService([BrokenProvider()], FakeMarket(),
        forecast_builder=lambda *args: {}, event_provider=Events(), provider_attempts=1)
    # Deliberately reject the stock for budget; the event remains visible for research.
    day = (date(2023, 1, 1) + timedelta(days=799)).isoformat()
    report = await service.discover(DiscoveryRequest(business_date=day, budget=100))
    assert report.source_family == 'EASTMONEY_EVENTS'
    assert report.funnel.raw_constituent_count == 2
    assert report.funnel.scope_excluded_count == 1
    assert report.funnel.constituent_count == 1
    assert report.strength_watchlist[0]['code'] == '605058'
    assert report.strength_watchlist[0]['rejection_reasons'] == ['OVER_BUDGET']
    assert report.discovery_audit['misses'][0]['reasons'] == ['OVER_BUDGET']
    assert report.final_candidates == []
