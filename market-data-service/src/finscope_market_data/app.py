from __future__ import annotations

from finscope_market_data.forecast.joint_snapshot import JointSnapshotStore

import asyncio
import logging
import sqlite3
from .research_archive import maintain as maintain_research_archive
from .research_price_coverage import maintain as maintain_research_prices
from .worker_owner import WorkerOwner, WorkerTasks
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from finscope_market_data.forecast.trading_calendar import previous_session, next_session, event_window
from finscope_market_data.forecast import calendar_update
from finscope_market_data.forecast.schemas import SingleStockForecastRequest
from finscope_market_data.forecast.service import build_forecast
from finscope_market_data.forecast.panel import PanelArtifactStore
from finscope_market_data.forecast.peer_context import research_context
from finscope_market_data.overnight.models import OvernightRequest, CapturePlan
from finscope_market_data.overnight.capture import OvernightCapture
from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.automation_models import AutomationContext
from finscope_market_data.overnight import industry_flow
from finscope_market_data.overnight.scanner import OvernightCandidateScanner
from finscope_market_data.overnight.validation import summarize as summarize_overnight
from finscope_market_data.overnight.provider import OvernightMinuteProvider
from finscope_market_data.overnight.store import OvernightStore
from finscope_market_data.overnight.daily_inputs import OvernightDailyInputs
from finscope_market_data.overnight.service import OvernightService
from finscope_market_data.overnight.history_backfill import OvernightHistoryBackfill
from finscope_market_data.overnight.index_history import OvernightIndexHistory
from finscope_market_data.overnight.joint_research import OvernightJointResearch
from finscope_market_data.overnight.joint_worker import OvernightJointWorker
from finscope_market_data.overnight.validation_worker import OvernightValidationWorker
from finscope_market_data.overnight.context_capture import OvernightContextCapture
from finscope_market_data.overnight.action_verification import OvernightActionVerification
from finscope_market_data.providers import baostock_session
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
from finscope_market_data.providers.baostock_minutes import BaostockMinuteHistoryProvider
from finscope_market_data.discovery.event_provider import MarketEventProvider
from finscope_market_data.discovery.recall_archive import DiscoveryRecallArchive, load_archive_summary
from finscope_market_data.discovery.providers import TonghuashunHotSectorProvider
from finscope_market_data.discovery.trading_scope import TradingScopePolicy
from finscope_market_data.discovery.schemas import (
    DiscoveryEvaluationRequest,
    DiscoveryRequest,
)
from finscope_market_data.discovery.evaluation import evaluate_discovery_outcomes
from finscope_market_data.discovery.service import (
    DiscoveryBarsSnapshot,
    StockDiscoveryService,
)
from finscope_market_data.health import ProviderHealthRegistry
from finscope_market_data.holding_policy import (
    HoldingStrategySettlementRequest,
    HoldingStrategyRequest,
    evaluate_holding_strategy,
    settle_holding_strategy,
)
from finscope_market_data.holding_analysis import (
    HoldingAnalysisRequest,
    analyze_holding,
)
from finscope_market_data.models import DataCapability, DataEnvelope, QualityStatus, StockSymbol
from finscope_market_data.providers.akshare_provider import AkshareProvider
from finscope_market_data.providers.eastmoney import EastmoneyProvider
from finscope_market_data.providers.fuyao import (
    FuyaoAsyncApiClient,
    FuyaoConstituentProvider,
    FuyaoMarketDumpClient,
    FuyaoMarketDataProvider,
    FuyaoSyncApiClient,
)
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.http import ProviderHttpClient, configure_direct_market_access
from finscope_market_data.providers.index_daily import (
    EastmoneyIndexDailyProvider,
    SinaIndexDailyProvider,
)
from finscope_market_data.providers.pytdx_provider import PytdxQuoteProvider
from finscope_market_data.providers.sina import SinaCapitalFlowProvider, SinaQuoteProvider
from finscope_market_data.providers.tencent import TencentQuoteProvider
from finscope_market_data.providers.tencent_minutes import TencentMinuteBarProvider
from finscope_market_data.providers.tencent_market import TencentMarketSnapshotService
from finscope_market_data.providers.sina_financials import SinaFinancialStatementsProvider
from finscope_market_data.providers.tdx_package import TdxDailyPackageService
from finscope_market_data.providers.tencent_daily import TencentDailyBarProvider
from finscope_market_data.providers.baostock_daily import BaostockDailyBarProvider
from finscope_market_data.router import ProviderRouter
from finscope_market_data.settings import Settings
from finscope_market_data.sectors import TonghuashunSectorService
from finscope_market_data.sector_history import TonghuashunSectorHistoryService
from finscope_market_data.snapshot_store import SnapshotStore, snapshot_busy
from finscope_market_data.daily_research import DailyResearchService
from finscope_market_data.research_members import ResearchMemberService
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.breadth import MarketBreadthService


def build_router(settings: Settings | None = None) -> ProviderRouter:
    configure_direct_market_access()
    config = settings or Settings()
    minutes = TencentMinuteBarProvider()
    providers: list[Any] = [
        TencentDailyBarProvider(),
        minutes,
        *minutes.closed_endpoints(),
        BaostockDailyBarProvider(),
        SinaFinancialStatementsProvider(),
        EastmoneyIndexDailyProvider(),
        SinaIndexDailyProvider(),
        TencentQuoteProvider(),
        SinaQuoteProvider(),
        SinaCapitalFlowProvider(),
        AkshareProvider(),
        PytdxQuoteProvider(),
        EastmoneyProvider(),
    ]
    if config.fuyao_api_key.strip():
        providers.insert(
            0,
            FuyaoMarketDataProvider(
                FuyaoAsyncApiClient(
                    api_key=config.fuyao_api_key,
                    base_url=config.fuyao_base_url,
                    http=ProviderHttpClient(
                        timeout_seconds=config.fuyao_timeout_seconds,
                        minimum_interval_seconds=(
                            config.fuyao_minimum_interval_seconds
                        ),
                    ),
                )
            ),
        )
    return ProviderRouter(
        providers=providers,
        snapshots=SnapshotStore(config.data_dir / "market-data-snapshots.db"),
        health=ProviderHealthRegistry(
            failure_threshold=config.failure_threshold,
            open_seconds=config.circuit_open_seconds,
        ),
        max_retries=config.max_retries,
        retry_delay_seconds=config.retry_delay_seconds,
        daily_bar_retry_cooldown_seconds=config.daily_bar_retry_cooldown_seconds,
        request_budget_seconds=config.request_budget_seconds,
        provider_timeout_seconds=config.provider_timeout_seconds,
    )


def create_app(
    router: ProviderRouter | None = None,
    discovery: StockDiscoveryService | None = None,
    sectors: TonghuashunSectorService | None = None,
    sector_history: TonghuashunSectorHistoryService | None = None,
    breadth: MarketBreadthService | None = None,
    market_dumps: Any | None = None,
    settings: Settings | None = None,
    *,
    refresh_calendar: bool = False,
) -> FastAPI:
    configure_direct_market_access()
    config = settings or Settings()
    panel_store = PanelArtifactStore(config.data_dir / "quant")
    tdx_packages = TdxDailyPackageService(config.data_dir / "tdx-daily-packages")
    tencent_market = TencentMarketSnapshotService(config.data_dir / "official-stock-directory.json",
                                                 universe_loader=tdx_packages.active_symbols)
    joint_store = JointSnapshotStore(config.data_dir / "quant" / "next-session-joint.json")
    daily_store = SnapshotStore(config.data_dir / "market-data-snapshots.db")
    discovery_directory = config.data_dir / "discovery-research"
    overnight = OvernightService(OvernightStore(config.data_dir / "overnight-research.db"), OvernightMinuteProvider(),
        daily_inputs=OvernightDailyInputs(daily_store, [config.data_dir / "tdx-daily-packages", config.data_dir / "paper-cross-daily-packages"]))

    automation = OvernightAutomation(overnight, OvernightCandidateScanner(fallback=tencent_market,
        factor_directory=config.data_dir / 'discovery-research', package_directories=overnight.daily_inputs.directories),
                                     config.data_dir / 'discovery-research')
    capture = OvernightCapture(overnight, automation.opening)
    overnight.joint = OvernightJointResearch(overnight.store, automation.store, overnight.daily_inputs.directories)
    joint_worker = OvernightJointWorker(automation, overnight.joint)
    history_backfill = OvernightHistoryBackfill(automation, BaostockMinuteHistoryProvider(),
        daily_store)

    paper = PaperLab(config.data_dir / "paper-trading.db", lambda: application.state.router, overnight.store,
                     history_backfill.provider, overnight.provider, name_lookup=tencent_market.cached_names,
                     decision_url=config.paper_decision_url,
                     index_store=SnapshotStore(config.data_dir / "market-data-snapshots.db"))

    worker_owner = WorkerOwner(config.data_dir)

    @asynccontextmanager
    async def background(application: FastAPI):
        from .paper import personal_jobs, personal_portfolio
        from .paper.alpha_daily import maintain as maintain_alpha
        from .paper.alpha_pair import maintain as maintain_pair
        from .paper.alpha_registry import bootstrap as register_alpha_versions
        from .paper.alpha_research_accounts import maintain as maintain_research_accounts
        from .paper.continuous_comparison import enroll as enroll_allocation_studies
        from .paper.cross_live import run as maintain_cross_section
        from .paper.opportunity_runtime import maintain as maintain_opportunities

        if not await asyncio.to_thread(daily_store.enable_concurrent_reads):
            logging.getLogger(__name__).warning("行情快照库未能启用 WAL，继续使用现有日志模式")
        await asyncio.to_thread(register_alpha_versions, config.data_dir)
        await asyncio.to_thread(enroll_allocation_studies, paper)
        personal = personal_jobs.isolated(paper)
        context_capture = OvernightContextCapture(
            automation, application.state.router, config.data_dir / "stock-discovery-constituents.json",
            config.data_dir / "quant" / "industry-membership-history.json", market_loader=tencent_market.fetch,
        )
        async with WorkerTasks() as tasks:
            stop = tasks.stop
            if refresh_calendar and config.fuyao_api_key.strip():
                tasks.start(calendar_update.maintain(config.data_dir, application.state.market_dumps.api, stop), cancel=True)
            tasks.start(maintain_research_archive(config.data_dir, stop, paper.index_store), cancel=True)
            tasks.start(maintain_research_prices(config.data_dir, application.state.router, stop), cancel=True)
            tasks.start(maintain_research_accounts(config.data_dir, paper, stop))
            tasks.start(maintain_opportunities(config.data_dir, paper, stop), cancel=True)
            tasks.start(maintain_pair(config.data_dir, paper, stop))
            tasks.start(maintain_alpha(config.data_dir, application.state.router, stop, paper))
            tasks.start(paper.datasets.run(stop))
            tasks.start(personal.jobs.run(stop))
            tasks.start(personal_jobs.automatic(personal, stop))
            tasks.start(maintain_cross_section(personal, stop, review=personal_portfolio.evening))
            tasks.start(paper.jobs.run(stop))
            tasks.start(paper.run(stop))
            tasks.start(maintain_cross_section(paper, stop))
            tasks.start(capture.run(stop))
            tasks.start(automation.run(stop))
            tasks.start(history_backfill.run(stop))
            tasks.start(joint_worker.run(stop))
            tasks.start(OvernightValidationWorker(automation, overnight.joint).run(stop))
            tasks.start(context_capture.run(stop))
            tasks.start(OvernightActionVerification(automation, BaostockActionProvider()).run(stop))
            tasks.start(OvernightIndexHistory(automation, application.state.router).run(stop))
            yield

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        now = automation.clock()
        denied_at = automation.store.last_backfill_failure(baostock_session.DENIED_ERROR, now)
        baostock_session.restore_cooldown(denied_at, now)
        if application.state.router is None:
            application.state.router = build_router(config)
        if application.state.discovery is None:
            constituent_providers: list[object] = []
            if config.fuyao_api_key.strip():
                constituent_providers.append(
                    FuyaoConstituentProvider(
                        FuyaoSyncApiClient(
                            api_key=config.fuyao_api_key,
                            base_url=config.fuyao_base_url,
                            timeout_seconds=config.fuyao_timeout_seconds,
                            minimum_interval_seconds=(
                                config.fuyao_minimum_interval_seconds
                            ),
                        )
                    )
                )
            application.state.discovery = StockDiscoveryService(
                event_provider=MarketEventProvider(config.data_dir / "discovery-events"),
                recall_archive=DiscoveryRecallArchive(discovery_directory, application.state.router.snapshots.path),
                providers=[
                    TonghuashunHotSectorProvider(),
                ],
                constituent_providers=constituent_providers,
                market=_RouterDiscoveryMarket(application.state.router),
                universe_snapshot_path=config.data_dir / "stock-discovery-universe.json",
                constituent_snapshot_path=(
                    config.data_dir / "stock-discovery-constituents.json"
                ),
                panel_store=panel_store,
                joint_store=joint_store,
                training_store=application.state.router.snapshots,
            )
        if application.state.sectors is None:
            application.state.sectors = TonghuashunSectorService()
        if application.state.sector_history is None:
            application.state.sector_history = TonghuashunSectorHistoryService()
        if application.state.breadth is None:
            application.state.breadth = MarketBreadthService(
                snapshot_store=application.state.router.snapshots,
                tdx_loader=tdx_packages.fetch,
                tencent_loader=tencent_market.fetch,
            )
        if application.state.market_dumps is None:
            application.state.market_dumps = FuyaoMarketDumpClient(
                FuyaoAsyncApiClient(
                    api_key=config.fuyao_api_key,
                    base_url=config.fuyao_base_url,
                    http=ProviderHttpClient(
                        timeout_seconds=config.fuyao_timeout_seconds,
                        minimum_interval_seconds=(
                            config.fuyao_minimum_interval_seconds
                        ),
                    ),
                )
            )
        if refresh_calendar:
            calendar_update.restore(config.data_dir)
        try:
            async with worker_owner.manage(lambda: background(application)):
                yield
        finally:
            close_errors: list[Exception] = []
            close_discovery = getattr(application.state.discovery, "close", None)
            if callable(close_discovery):
                try:
                    await asyncio.to_thread(close_discovery)
                except Exception as error:
                    close_errors.append(error)
            close_market_dumps = getattr(
                application.state.market_dumps, "aclose", None
            )
            if callable(close_market_dumps):
                try:
                    await close_market_dumps()
                except Exception as error:
                    close_errors.append(error)
            try:
                await application.state.router.aclose()
            except Exception as error:
                close_errors.append(error)
            if close_errors:
                raise close_errors[0]

    application = FastAPI(
        title="FinScope Market Data Service",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.include_router(paper.routes())
    application.state.router = router
    application.state.discovery = discovery
    application.state.sectors = sectors
    application.state.sector_history = sector_history
    application.state.breadth = breadth
    application.state.market_dumps = market_dumps

    @application.get("/v1/discoveries/industries")
    def discover_industries():
        from .industry_discovery import industry_snapshot
        return industry_snapshot(config.data_dir)

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "UP", "service": "finscope-market-data"}

    @application.get("/ready")
    async def readiness() -> JSONResponse:
        current = _router(application)
        snapshot_ready, snapshot_status = await asyncio.to_thread(current.snapshots.check_ready)
        providers_ready = bool(current.providers)
        ready = snapshot_ready and providers_ready and worker_owner.role != "FAILED"
        return JSONResponse(
            status_code=200 if ready else 503,
            headers={"X-FinScope-Workers": worker_owner.role},
            content={
                "status": "READY" if ready else "NOT_READY",
                "checks": {
                    "snapshot_store": snapshot_status,
                    "providers": "UP" if providers_ready else "NO_PROVIDERS",
                },
            },
        )

    @application.get("/v1/providers/health")
    async def provider_health() -> list[dict[str, Any]]:
        current = _router(application)
        return [item.model_dump(mode="json") for item in current.health.list(current.providers)]

    @application.get("/v1/market-dumps/{kind}/download-url")
    async def market_dump_download_url(
        kind: Literal["daily-k", "daily-k-10d", "adjustment-factors"],
    ) -> JSONResponse:
        try:
            result = await application.state.market_dumps.download_url(kind)
        except ProviderError as error:
            raise HTTPException(
                status_code=503,
                detail={
                    "error_type": error.error_type,
                    "message": str(error),
                    "retryable": error.retryable,
                },
            ) from error
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result),
            headers={"Cache-Control": "no-store, private"},
        )

    @application.get("/v1/sectors/{category}")
    async def sectors_catalog(
        category: Literal["INDUSTRY", "CONCEPT"],
    ) -> JSONResponse:
        try:
            result = await asyncio.to_thread(application.state.sectors.fetch, category)
        except ProviderError as error:
            logging.getLogger(__name__).warning('Sector catalog unavailable category=%s errorType=%s', category, error.error_type)
            raise HTTPException(status_code=503, detail={'error_type': error.error_type,
                'message': '板块目录来源暂不可用', 'retryable': error.retryable}) from error
        except Exception as error:
            logging.getLogger(__name__).exception('Sector catalog parsing failed category=%s', category)
            raise HTTPException(status_code=503, detail={'error_type': 'SECTOR_SCHEMA_DRIFT',
                'message': '板块目录解析失败，保留最近一次成功数据', 'retryable': False}) from error
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json")),
        )

    @application.get("/v1/sectors/INDUSTRY/history")
    async def sector_history(
        business_date: date | None = Query(default=None),
        window: int = Query(default=60, ge=20, le=120),
    ) -> JSONResponse:
        requested = business_date or _previous_weekday(date.today())
        result = await asyncio.to_thread(
            application.state.sector_history.fetch,
            requested,
            window,
        )
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json")),
        )

    def research_services() -> tuple[DailyResearchService, ResearchMemberService]:
        if not hasattr(application.state, "daily_research"):
            provider_router = _router(application)
            application.state.daily_research = DailyResearchService(
                provider_router.snapshots,
                name_snapshot_path=config.data_dir / "stock-discovery-constituents.json",
            )
            application.state.research_members = ResearchMemberService(provider_router)
        return application.state.daily_research, application.state.research_members

    @application.post("/v1/markets/CN-A/daily-research/members/{instrument_code}")
    async def ensure_research_member(instrument_code: str, business_date: date = Query(...)) -> JSONResponse:
        _, service = research_services()
        try:
            result = await service.ensure(business_date, instrument_code)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return JSONResponse(content=result.model_dump(mode="json"))

    @application.get("/v1/markets/CN-A/daily-research")
    async def daily_research(business_date: date = Query(...)) -> JSONResponse:
        service, _ = research_services()
        result = await asyncio.to_thread(service.fetch, business_date)
        return JSONResponse(content=result.model_dump(mode="json"))

    breadth_requests: dict[date, asyncio.Task] = {}

    async def fetch_breadth(day: date):
        try:
            return await asyncio.to_thread(application.state.breadth.fetch, day)
        finally:
            breadth_requests.pop(day, None)

    @application.get("/v1/markets/CN-A/breadth")
    async def market_breadth(
        business_date: date | None = Query(default=None),
    ) -> JSONResponse:
        requested = business_date
        if requested is None:
            requested = await asyncio.to_thread(
                application.state.breadth.latest_trade_date
            )
        task = breadth_requests.get(requested)
        if task is None:
            task = asyncio.create_task(fetch_breadth(requested))
            breadth_requests[requested] = task
            # A disconnected client may leave the shared scan with no remaining waiter.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        try:
            result = await asyncio.shield(task)
        except sqlite3.OperationalError as error:
            if not snapshot_busy(error):
                raise
            raise HTTPException(status_code=503, detail="本地行情快照库繁忙，请稍后重试") from error
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json")),
        )

    @application.post("/v1/quant/single-stock-forecasts")
    async def single_stock_forecast(request: SingleStockForecastRequest) -> JSONResponse:
        market = _market_for_code(request.code)
        symbol = StockSymbol(market=market, code=request.code)
        envelope = await _router(application).fetch(
            DataCapability.DAILY_BARS,
            symbol,
            limit=5000,
        )
        if envelope.data is not None and any(
            bar.adjustment != "QFQ" for bar in envelope.data
        ):
            envelope = await _router(application).fetch(
                DataCapability.DAILY_BARS,
                symbol,
                limit=5000,
                force_refresh=True,
            )
        if envelope.data is None:
            raise HTTPException(status_code=503, detail="前复权历史行情当前不可用")
        market_symbol = StockSymbol(market="SH", code="000300")
        market_envelope = await _router(application).fetch(
            DataCapability.DAILY_BARS,
            market_symbol,
            limit=5000,
        )
        market_bars = market_envelope.data or []
        context = await asyncio.to_thread(research_context, envelope.data, market_bars=market_bars,
            store=_router(application).snapshots, membership_path=config.data_dir / 'stock-discovery-constituents.json',
            history_path=config.data_dir / 'quant' / 'industry-membership-history.json')
        context_warnings = list(envelope.warnings)
        if context.market_coverage < 0.95:
            context_warnings.append("沪深300上下文覆盖不足，相关特征已按中性值降级")
        if context.industry_coverage < 0.95:
            context_warnings.append("已知行业成员的同行动量历史覆盖不足，缺失日期使用中性值")
        scope = TradingScopePolicy().classify(request.code)
        if scope.reason == "NO_STAR_MARKET_PERMISSION":
            context_warnings.append("该标的属于科创板，当前账户不可交易，本报告仅供研究")
        result = await asyncio.to_thread(
            build_forecast,
            envelope.data,
            instrument_code=f"{request.code}.{market}",
            source_code=envelope.source_code or "UNKNOWN",
            source_family=envelope.source_family or "UNKNOWN",
            quality_status=envelope.quality_status.value,
            warnings=context_warnings,
            horizon_days=request.horizon_days,
            context=context,
            panel_artifact=panel_store.load(request.horizon_days),
            joint_snapshot=joint_store.load(),
        )
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json", by_alias=True)),
        )

    @application.get("/v1/quant/overnight/automation")
    async def automation_status(summary: bool = False, performance: bool = False,
                                include_pool: bool = Query(default=True, alias='includePool')):
        return await asyncio.to_thread(automation.status, summary=summary, performance=performance,
                                       include_pool=include_pool)

    @application.post("/v1/quant/overnight/automation/context")
    async def automation_context(context: AutomationContext):
        return await asyncio.to_thread(automation.sync_context, context)

    @application.post("/v1/quant/overnight/automation/industry-flows")
    async def sync_industry_flows(archive: industry_flow.FlowArchive):
        try:
            return await asyncio.to_thread(industry_flow.sync, automation, archive)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @application.get("/v1/quant/overnight/capture")
    async def capture_status():
        return await asyncio.to_thread(capture.status)

    @application.post("/v1/quant/overnight/capture")
    async def configure_capture(plan: CapturePlan):
        return await asyncio.to_thread(capture.configure, plan)

    @application.get("/v1/quant/overnight/validation")
    async def overnight_validation():
        return await asyncio.to_thread(summarize_overnight, overnight.store)

    @application.post("/v1/quant/overnight/generate")
    async def generate_overnight(request: OvernightRequest):
        return await asyncio.to_thread(overnight.generate, request)

    @application.get("/v1/quant/overnight/history")
    async def overnight_history():
        return await asyncio.to_thread(overnight.store.history)

    @application.post("/v1/quant/overnight/settle")
    async def settle_overnight():
        return await asyncio.to_thread(capture.refresh_outcomes)

    @application.post("/v1/quant/holding-strategies/evaluate")
    async def holding_strategy(
        request: HoldingStrategyRequest,
    ) -> JSONResponse:
        result = evaluate_holding_strategy(request)
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json", by_alias=True)),
            headers={"Cache-Control": "no-store, private"},
        )

    @application.post("/v1/quant/holding-strategies/settle")
    async def settle_holding_decision(
        request: HoldingStrategySettlementRequest,
    ) -> JSONResponse:
        result = settle_holding_strategy(request)
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json", by_alias=True)),
            headers={"Cache-Control": "no-store, private"},
        )

    @application.post("/v1/quant/holding-analyses")
    async def holding_analysis(request: HoldingAnalysisRequest) -> JSONResponse:
        code, market = request.instrument_code.split(".")
        envelope = await _router(application).fetch(
            DataCapability.DAILY_BARS,
            StockSymbol(market=market, code=code),
            limit=5000,
        )
        if envelope.data is None:
            raise HTTPException(status_code=503, detail="持仓历史行情当前不可用")
        try:
            result = analyze_holding(
                request,
                envelope.data,
                source_code=envelope.source_code or "UNKNOWN",
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json", by_alias=True)),
            headers={"Cache-Control": "no-store, private"},
        )

    @application.post("/v1/quant/stock-discoveries")
    async def stock_discovery(request: DiscoveryRequest) -> JSONResponse:
        result = await application.state.discovery.discover(request)
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json")),
        )

    @application.get("/v1/quant/stock-discoveries/{business_date}/archive-summary")
    def stock_discovery_archive(business_date: date) -> JSONResponse:
        try:
            summary = load_archive_summary(discovery_directory, business_date)
        except OSError as error:
            raise HTTPException(status_code=503, detail="股票发现存档暂时不可读") from error
        return JSONResponse(content=summary, headers={"Cache-Control": "no-store, private"})

    @application.post("/v1/quant/stock-discovery-evaluations")
    async def stock_discovery_evaluation(
        request: DiscoveryEvaluationRequest,
    ) -> JSONResponse:
        result = evaluate_discovery_outcomes(request)
        return JSONResponse(
            status_code=200,
            content=jsonable_encoder(result.model_dump(mode="json")),
        )

    @application.get("/v1/stocks/{market}/{code}/quote")
    async def quote(
        market: str,
        code: str,
        provider_family: str | None = Query(default=None),
        provider_mode: bool = Query(default=False),
    ):
        return _response(
            await _fetch(
                application,
                DataCapability.QUOTE,
                market,
                code,
                provider_family=provider_family,
                provider_mode=provider_mode,
            )
        )

    @application.get("/v1/stocks/{market}/{code}/daily-bars")
    async def daily_bars(
        market: str,
        code: str,
        limit: int = Query(default=250, ge=1, le=5000),
        refresh: bool = Query(default=False),
        include_current: bool | None = Query(default=None),
    ):
        return _response(
            await _fetch(
                application,
                DataCapability.DAILY_BARS,
                market,
                code,
                limit=limit,
                force_refresh=refresh,
                include_current=include_current,
            )
        )

    @application.get("/v1/stocks/{market}/{code}/minute-bars")
    async def minute_bars(market: str, code: str,
                          frequency: Literal[1, 5, 15, 30, 60] = Query(default=5),
                          limit: int = Query(default=240, ge=1, le=320)):
        return _response(await _fetch(application, DataCapability.MINUTE_BARS, market, code,
                                      frequency=frequency, limit=limit))

    @application.get("/v1/stocks/{market}/{code}/capital-flow")
    async def capital_flow(
        market: str,
        code: str,
        require_minute: bool = Query(default=False),
        provider_mode: bool = Query(default=False),
    ):
        return _response(
            await _fetch(
                application,
                DataCapability.CAPITAL_FLOW,
                market,
                code,
                require_minute=require_minute,
                provider_mode=provider_mode,
            )
        )

    @application.get("/v1/stocks/{market}/{code}/profile")
    async def profile(market: str, code: str):
        return _response(await _fetch(application, DataCapability.PROFILE, market, code))

    @application.get("/v1/stocks/{market}/{code}/financial-statements")
    async def financial_statements(
        market: str,
        code: str,
        period_end: str,
        report_type: str,
        scope: str = "CONSOLIDATED",
    ):
        return _response(
            await _fetch(
                application,
                DataCapability.FINANCIAL_STATEMENTS,
                market,
                code,
                period_end=period_end,
                report_type=report_type,
                scope=scope,
            )
        )

    @application.get("/v1/stocks/{market}/{code}/valuation")
    async def valuation(market: str, code: str):
        return _response(
            await _fetch(
                application,
                DataCapability.VALUATION_SNAPSHOT,
                market,
                code,
            )
        )

    @application.get("/v1/stocks/{market}/{code}/corporate-actions")
    async def corporate_actions(
        market: str,
        code: str,
        from_date: str | None = Query(default=None),
        to_date: str | None = Query(default=None),
    ):
        return _response(
            await _fetch(
                application,
                DataCapability.CORPORATE_ACTIONS,
                market,
                code,
                from_date=from_date,
                to_date=to_date,
            )
        )

    @application.get("/v1/stocks/{market}/{code}/overview")
    async def overview(
        market: str,
        code: str,
        daily_limit: int = Query(default=120, ge=1, le=5000),
    ):
        symbol = StockSymbol(market=market, code=code)
        current = _router(application)
        capabilities = [
            DataCapability.QUOTE,
            DataCapability.DAILY_BARS,
            DataCapability.CAPITAL_FLOW,
            DataCapability.PROFILE,
        ]
        results = await asyncio.gather(
            *[
                current.fetch(
                    capability,
                    symbol,
                    **({"limit": daily_limit} if capability is DataCapability.DAILY_BARS else {}),
                )
                for capability in capabilities
            ]
        )
        datasets = {
            "quote": results[0].model_dump(mode="json"),
            "daily_bars": results[1].model_dump(mode="json"),
            "capital_flow": results[2].model_dump(mode="json"),
            "profile": results[3].model_dump(mode="json"),
        }
        quality = _overview_quality(results)
        payload = {
            "symbol": symbol.model_dump(mode="json"),
            "quality_status": quality.value,
            "datasets": datasets,
        }
        return JSONResponse(
            status_code=503 if quality is QualityStatus.UNAVAILABLE else 200,
            content=jsonable_encoder(payload),
        )

    @application.get("/v1/calendar/previous-session")
    def calendar_previous_session(before: date):
        previous = previous_session(before)
        if previous is None:
            raise HTTPException(status_code=503, detail="Verified exchange calendar unavailable for this date")
        return {"previous_session": previous.isoformat()}

    @application.get("/v1/calendar/next-session")
    def calendar_next_session(after: date):
        following = next_session(after)
        if following is None:
            raise HTTPException(status_code=503, detail="Verified exchange calendar unavailable for this date")
        return {"next_session": following.isoformat()}

    @application.get("/v1/calendar/event-window")
    def calendar_event_window(on_or_after: date):
        sessions = event_window(on_or_after)
        if sessions is None:
            raise HTTPException(status_code=503, detail="Verified exchange calendar unavailable for this window")
        return {"sessions": [value.isoformat() for value in sessions]}

    return application


def _previous_weekday(value: date) -> date:
    current = value
    while current.weekday() > 4:
        current -= timedelta(days=1)
    return current


async def _fetch(
    application: FastAPI,
    capability: DataCapability,
    market: str,
    code: str,
    **kwargs: Any,
) -> DataEnvelope[Any]:
    return await _router(application).fetch(
        capability,
        StockSymbol(market=market, code=code),
        **kwargs,
    )


def _router(application: FastAPI) -> ProviderRouter:
    current = application.state.router
    if current is None:
        raise RuntimeError("market data router is not initialized")
    return current


def _response(envelope: DataEnvelope[Any]) -> JSONResponse:
    return JSONResponse(
        status_code=503 if envelope.quality_status is QualityStatus.UNAVAILABLE else 200,
        content=jsonable_encoder(envelope.model_dump(mode="json")),
    )


def _overview_quality(results: list[DataEnvelope[Any]]) -> QualityStatus:
    statuses = {result.quality_status for result in results}
    if statuses == {QualityStatus.UNAVAILABLE}:
        return QualityStatus.UNAVAILABLE
    if QualityStatus.UNAVAILABLE in statuses or len(statuses) > 1:
        if statuses <= {QualityStatus.STALE_FALLBACK, QualityStatus.UNAVAILABLE}:
            return QualityStatus.STALE_FALLBACK
        return QualityStatus.PARTIAL_FRESH
    return results[0].quality_status


def _market_for_code(code: str) -> str:
    if code.startswith(("6", "5", "9")):
        return "SH"
    if code.startswith(("4", "8")):
        return "BJ"
    return "SZ"


class _RouterDiscoveryMarket:
    def __init__(self, router: ProviderRouter) -> None:
        self.router = router

    async def bars(self, market: str, code: str):
        envelope = await self.router.fetch(
            DataCapability.DAILY_BARS,
            StockSymbol(market=market, code=code),
            limit=1500,
        )
        return DiscoveryBarsSnapshot(
            bars=envelope.data or [],
            quality_status=envelope.quality_status.value,
            stale_age_seconds=envelope.stale_age_seconds,
            warnings=tuple(envelope.warnings),
        )


app = create_app(refresh_calendar=True)
