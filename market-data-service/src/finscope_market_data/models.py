from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Market(str, Enum):
    SH = "SH"
    SZ = "SZ"
    BJ = "BJ"


class DataCapability(str, Enum):
    QUOTE = "QUOTE"
    DAILY_BARS = "DAILY_BARS"
    MINUTE_BARS = "MINUTE_BARS"
    CAPITAL_FLOW = "CAPITAL_FLOW"
    PROFILE = "PROFILE"
    FINANCIAL_STATEMENTS = "FINANCIAL_STATEMENTS"
    VALUATION_SNAPSHOT = "VALUATION_SNAPSHOT"
    CORPORATE_ACTIONS = "CORPORATE_ACTIONS"


class QualityStatus(str, Enum):
    FRESH_PRIMARY = "FRESH_PRIMARY"
    FRESH_FALLBACK = "FRESH_FALLBACK"
    PARTIAL_FRESH = "PARTIAL_FRESH"
    STALE_FALLBACK = "STALE_FALLBACK"
    UNAVAILABLE = "UNAVAILABLE"


class MarketReturnDistributionBucket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    label: str
    lower_bound: float | None = None
    upper_bound: float | None = None
    count: int = Field(ge=0)
    ratio: float = Field(ge=0, le=1)


class MarketTrendBreadth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ma20_ratio: float | None = Field(default=None, ge=0, le=1)
    ma20_valid_count: int = Field(default=0, ge=0)
    ma60_ratio: float | None = Field(default=None, ge=0, le=1)
    ma60_valid_count: int = Field(default=0, ge=0)
    ma120_ratio: float | None = Field(default=None, ge=0, le=1)
    ma120_valid_count: int = Field(default=0, ge=0)
    ma250_ratio: float | None = Field(default=None, ge=0, le=1)
    ma250_valid_count: int = Field(default=0, ge=0)


class MarketNewHighLow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    high20_count: int = Field(default=0, ge=0)
    low20_count: int = Field(default=0, ge=0)
    valid20_count: int = Field(default=0, ge=0)
    high60_count: int = Field(default=0, ge=0)
    low60_count: int = Field(default=0, ge=0)
    valid60_count: int = Field(default=0, ge=0)
    high250_count: int = Field(default=0, ge=0)
    low250_count: int = Field(default=0, ge=0)
    valid250_count: int = Field(default=0, ge=0)


class MarketVolumePressure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    advance_amount: float = Field(default=0, ge=0)
    decline_amount: float = Field(default=0, ge=0)
    flat_amount: float = Field(default=0, ge=0)
    advance_amount_ratio: float | None = Field(default=None, ge=0, le=1)
    net_advancing_amount: float = 0
    trin: float | None = Field(default=None, ge=0)


class MarketBreadthMomentum(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mcclellan_oscillator: float | None = None
    breadth_thrust_ratio: float | None = Field(default=None, ge=0, le=1)
    status: Literal[
        "BULLISH_THRUST", "RECOVERING", "NEUTRAL", "WEAKENING", "UNAVAILABLE"
    ] = "UNAVAILABLE"


class MarketInternalHistoryPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_date: str
    advance_count: int = Field(ge=0)
    decline_count: int = Field(ge=0)
    flat_count: int = Field(ge=0)
    valid_count: int = Field(ge=1)
    advance_ratio: float = Field(ge=0, le=1)
    total_amount: float = Field(ge=0)
    median_change_pct: float
    ma20_ratio: float | None = Field(default=None, ge=0, le=1)
    ma60_ratio: float | None = Field(default=None, ge=0, le=1)
    ma120_ratio: float | None = Field(default=None, ge=0, le=1)
    ma250_ratio: float | None = Field(default=None, ge=0, le=1)
    new_high20_count: int = Field(default=0, ge=0)
    new_low20_count: int = Field(default=0, ge=0)
    new_high60_count: int = Field(default=0, ge=0)
    new_low60_count: int = Field(default=0, ge=0)
    new_high250_count: int = Field(default=0, ge=0)
    new_low250_count: int = Field(default=0, ge=0)
    net_advances: int
    advance_decline_line: int
    advance_amount: float = Field(default=0, ge=0)
    decline_amount: float = Field(default=0, ge=0)
    flat_amount: float = Field(default=0, ge=0)
    advance_amount_ratio: float | None = Field(default=None, ge=0, le=1)
    net_advancing_amount: float = 0
    trin: float | None = Field(default=None, ge=0)
    mcclellan_oscillator: float | None = None
    breadth_thrust_ratio: float | None = Field(default=None, ge=0, le=1)


class MarketBreadthSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["market-breadth-v3"] = "market-breadth-v3"
    market: Literal["CN-A"] = "CN-A"
    business_date: str
    source_code: str
    source_family: str
    quality_status: QualityStatus
    retrieved_at: datetime
    advance_count: int = Field(ge=0)
    decline_count: int = Field(ge=0)
    flat_count: int = Field(ge=0)
    valid_count: int = Field(ge=1)
    advance_ratio: float = Field(ge=0, le=1)
    total_amount: float = Field(ge=0)
    limit_up_count: int | None = Field(default=None, ge=0)
    limit_down_count: int | None = Field(default=None, ge=0)
    median_change_pct: float
    return_distribution: list[MarketReturnDistributionBucket] = Field(
        default_factory=list
    )
    trend_breadth: MarketTrendBreadth = Field(
        default_factory=MarketTrendBreadth
    )
    new_high_low: MarketNewHighLow = Field(default_factory=MarketNewHighLow)
    net_advances: int = 0
    advance_decline_line: int = 0
    volume_pressure: MarketVolumePressure = Field(default_factory=MarketVolumePressure)
    breadth_momentum: MarketBreadthMomentum = Field(default_factory=MarketBreadthMomentum)
    history: list[MarketInternalHistoryPoint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class StockSymbol(BaseModel):
    model_config = ConfigDict(frozen=True)

    market: Market
    code: str

    @field_validator("market", mode="before")
    @classmethod
    def normalize_market(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) != 6 or not normalized.isdigit():
            raise ValueError("A-share code must contain exactly six digits")
        return normalized

    @property
    def eastmoney_secid(self) -> str:
        return f"{'1' if self.market is Market.SH else '0'}.{self.code}"

    @property
    def prefixed_code(self) -> str:
        return f"{self.market.value.lower()}{self.code}"

    @property
    def cache_key(self) -> str:
        return f"{self.market.value}:{self.code}"

    @property
    def is_market_pulse_index(self) -> bool:
        return (self.market.value, self.code) in {
            ("SH", "000001"),
            ("SZ", "399001"),
            ("SZ", "399006"),
            ("SH", "000300"),
            ("SH", "000852"),
        }


class ProviderAttempt(BaseModel):
    provider_code: str
    provider_family: str
    success: bool
    duration_ms: int = Field(ge=0)
    error_type: str | None = None
    error_message: str | None = None
    retry_count: int = Field(default=0, ge=0)
    # Poll-only evidence. Do not replay it as a new observation from a saved envelope.
    latest_bar: datetime | None = Field(default=None, exclude=True)


class StockQuote(BaseModel):
    symbol: StockSymbol
    name: str | None = None
    price: float
    previous_close: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    change: float | None = None
    change_pct: float | None = None
    volume: float | None = None
    amount: float | None = None
    turnover_rate: float | None = None
    volume_ratio: float | None = None
    pe_ratio: float | None = None
    pb_ratio: float | None = None
    market_cap: float | None = None
    circulating_market_cap: float | None = None
    bid_price: float | None = None
    ask_price: float | None = None
    observed_at: datetime


class DailyBar(BaseModel):
    symbol: StockSymbol
    trade_date: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None
    amplitude: float | None = None
    change_pct: float | None = None
    change: float | None = None
    turnover_rate: float | None = None
    adjustment: Literal["QFQ", "NONE"] = "NONE"
    is_complete: bool = True


class MinutePriceBar(BaseModel):
    symbol: StockSymbol
    observed_at: datetime
    frequency_minutes: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None
    adjustment: Literal["NONE"] = "NONE"


class CapitalFlowPoint(BaseModel):
    symbol: StockSymbol
    granularity: str
    observed_at: datetime
    price: float | None = None
    change_pct: float | None = None
    main_net_inflow: float | None = None
    main_net_inflow_ratio: float | None = None
    super_large_net_inflow: float | None = None
    super_large_net_inflow_ratio: float | None = None
    large_net_inflow: float | None = None
    large_net_inflow_ratio: float | None = None
    medium_net_inflow: float | None = None
    medium_net_inflow_ratio: float | None = None
    small_net_inflow: float | None = None
    small_net_inflow_ratio: float | None = None
    volume: float | None = None
    amount: float | None = None
    turnover_rate: float | None = None
    volume_ratio: float | None = None
    quality_status: str = "COMPLETE"


class CapitalFlowData(BaseModel):
    minute_points: list[CapitalFlowPoint] = Field(default_factory=list)
    daily_points: list[CapitalFlowPoint] = Field(default_factory=list)
    turnover_rate: float | None = None
    volume_ratio: float | None = None
    warnings: list[str] = Field(default_factory=list)


class StockProfile(BaseModel):
    symbol: StockSymbol
    name: str | None = None
    industry: str | None = None
    concepts: list[str] = Field(default_factory=list)
    listing_date: str | None = None
    total_shares: float | None = None
    circulating_shares: float | None = None
    fields: dict[str, str | float | None] = Field(default_factory=dict)


class StockValuationSnapshot(BaseModel):
    symbol: StockSymbol
    name: str | None = None
    pe_ttm: float | None = None
    pe_mrq: float | None = None
    pb_mrq: float | None = None
    ps_ttm: float | None = None
    pcf_ttm: float | None = None
    observed_at: datetime


class CorporateAction(BaseModel):
    ex_date: str
    pay_date: str | None = None
    listing_date: str | None = None
    event_types: list[str] = Field(default_factory=list)
    dividend_per_share: float = 0
    per_share_bonus: float = 0
    allotment_ratio: float = 0
    allotment_price: float | None = None
    currency: str = "CNY"


class CorporateActionsData(BaseModel):
    symbol: StockSymbol
    items: list[CorporateAction] = Field(default_factory=list)


class FinancialStatementType(str, Enum):
    INCOME = "INCOME"
    BALANCE_SHEET = "BALANCE_SHEET"
    CASH_FLOW = "CASH_FLOW"


class FinancialReportMeta(BaseModel):
    symbol: StockSymbol
    period_end: str
    report_type: str
    scope: str = "CONSOLIDATED"
    published_at: datetime | None = None
    audited: bool | None = None
    currency: str = "CNY"


class FinancialStatementValue(BaseModel):
    source_label: str
    concept_code: str | None = None
    period_role: str
    value: str | None = None
    unit_multiplier: str = "1"
    source_field: str | None = None


class FinancialStatement(BaseModel):
    statement_type: FinancialStatementType
    values: list[FinancialStatementValue] = Field(default_factory=list)


class FinancialStatementsData(BaseModel):
    report: FinancialReportMeta
    statements: list[FinancialStatement] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


PayloadT = TypeVar("PayloadT")


class DataEnvelope(BaseModel, Generic[PayloadT]):
    capability: DataCapability
    symbol: StockSymbol
    quality_status: QualityStatus
    source_code: str | None = None
    source_family: str | None = None
    as_of: datetime | None = None
    retrieved_at: datetime
    stale_age_seconds: int | None = Field(default=None, ge=0)
    warnings: list[str] = Field(default_factory=list)
    attempts: list[ProviderAttempt] = Field(default_factory=list)
    coverage_limit: int | None = Field(default=None, ge=1)
    data: PayloadT | None = None


class ProviderHealth(BaseModel):
    provider_code: str
    provider_family: str
    capabilities: set[DataCapability]
    state: str
    consecutive_failures: int = 0
    open_until: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_error: str | None = None
