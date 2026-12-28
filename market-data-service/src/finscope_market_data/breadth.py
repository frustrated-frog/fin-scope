from __future__ import annotations

import sqlite3
import statistics
from collections import deque
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from finscope_market_data.models import (
    MarketBreadthSnapshot,
    MarketBreadthMomentum,
    MarketInternalHistoryPoint,
    MarketNewHighLow,
    MarketReturnDistributionBucket,
    MarketTrendBreadth,
    MarketVolumePressure,
    QualityStatus,
)
from finscope_market_data.snapshot_store import SnapshotStore, snapshot_busy


FrameLoader = Callable[[], Any]
PoolLoader = Callable[[str], Any]
CalendarLoader = Callable[[], Any]


class _DailyInternals(NamedTuple):
    day: date
    revision: int
    history: list[MarketInternalHistoryPoint]
    counts: dict[int, int]


class MarketBreadthService:
    def __init__(
        self,
        eastmoney_loader: FrameLoader | None = None,
        sina_loader: FrameLoader | None = None,
        limit_up_loader: PoolLoader | None = None,
        limit_down_loader: PoolLoader | None = None,
        now_provider: Callable[[], datetime] | None = None,
        today_provider: Callable[[], date] | None = None,
        snapshot_store: SnapshotStore | None = None,
        calendar_loader: CalendarLoader | None = None,
        tdx_loader: Callable[[date], Any] | None = None,
        tencent_loader: Callable[[date], Any] | None = None,
    ) -> None:
        self._eastmoney_loader = eastmoney_loader or self._load_eastmoney
        self._sina_loader = sina_loader or self._load_sina
        self._limit_up_loader = limit_up_loader or self._load_limit_up
        self._limit_down_loader = limit_down_loader or self._load_limit_down
        self._now_provider = now_provider or _shanghai_now
        self._today_provider = today_provider or (lambda: _shanghai_now().date())
        self._snapshot_store = snapshot_store
        self._calendar_loader = calendar_loader or self._load_calendar
        self._tdx_loader = tdx_loader
        self._tencent_loader = tencent_loader
        self._last_internals: _DailyInternals | None = None

    def _persist(self, result: MarketBreadthSnapshot) -> MarketBreadthSnapshot:
        if self._snapshot_store is not None:
            try:
                self._snapshot_store.save_market_breadth(result)
            except sqlite3.OperationalError as error:
                if not snapshot_busy(error):
                    raise
                result.warnings.append("本地行情快照库繁忙，未保存本次市场宽度结果")
        return result

    def fetch(self, business_date: date) -> MarketBreadthSnapshot:
        today = self._today_provider()
        frozen = None
        if self._snapshot_store is not None:
            frozen = self._snapshot_store.load_market_breadth(business_date.isoformat())
        official_warning = None
        local_now = self._now_provider()
        if (self._tdx_loader is not None and business_date <= today
                and (business_date < today or local_now.hour >= 16)):
            if frozen is not None and frozen.source_family == "TDX":
                return frozen
            try:
                result = self._fetch_official(business_date)
            except sqlite3.Error:
                raise
            except Exception as error:
                official_warning = "通达信盘后包暂不可用，继续使用在线来源：" + _message(error)
            else:
                return self._persist(result)
        latest_trade_date = self.latest_trade_date()
        if business_date != latest_trade_date:
            if frozen is not None:
                return frozen
            if business_date < latest_trade_date:
                return self._fetch_historical(business_date)
            raise RuntimeError("请求日期晚于最近交易日，禁止使用当前现货回填")
        if frozen is not None and latest_trade_date < today:
            return frozen
        try:
            result = self._fetch_online(business_date)
            if official_warning:
                result.warnings.append(official_warning)
        except sqlite3.Error:
            raise
        except Exception as online_error:
            cached = (
                None
                if self._snapshot_store is None
                else self._snapshot_store.load_market_breadth(
                    business_date.isoformat()
                )
            )
            if cached is None:
                raise
            return cached.model_copy(
                update={
                    "quality_status": QualityStatus.STALE_FALLBACK,
                    "warnings": [
                        *cached.warnings,
                        f"在线全A行情不可用，已返回同业务日快照：{_message(online_error)}",
                    ],
                }
            )

        return self._persist(result)

    def _fetch_official(self, business_date: date) -> MarketBreadthSnapshot:
        records = self._tdx_loader(business_date)
        rows = [(record.change_pct, record.amount) for record in records
                if record.is_a_share and record.business_date == business_date
                and record.change_pct is not None]
        if not rows:
            raise RuntimeError("通达信盘后包没有可计算的 A 股记录")
        warnings = ["市场截面来自官方盘后包；新上市且没有有效昨收的股票不参与涨跌统计"]
        limit_up = self._pool_count(self._limit_up_loader, business_date, "涨停池", warnings)
        limit_down = self._pool_count(self._limit_down_loader, business_date, "跌停池", warnings)
        changes = [row[0] for row in rows]
        advance = sum(value > 0 for value in changes)
        decline = sum(value < 0 for value in changes)
        result = MarketBreadthSnapshot(
            business_date=business_date.isoformat(), source_code="TDX_OFFICIAL_DAILY_PACKAGE",
            source_family="TDX", quality_status=(QualityStatus.FRESH_PRIMARY
                if limit_up is not None and limit_down is not None else QualityStatus.PARTIAL_FRESH),
            retrieved_at=self._now_provider(), advance_count=advance, decline_count=decline,
            flat_count=len(rows)-advance-decline, valid_count=len(rows), advance_ratio=advance/len(rows),
            total_amount=sum(row[1] for row in rows), limit_up_count=limit_up, limit_down_count=limit_down,
            median_change_pct=statistics.median(changes), return_distribution=_return_distribution(changes),
            volume_pressure=_volume_pressure(rows), warnings=warnings,
        )
        self._attach_historical_internals(result, business_date, warnings)
        return result

    def _fetch_historical(self, business_date: date) -> MarketBreadthSnapshot:
        if self._snapshot_store is None:
            raise RuntimeError("历史业务日没有同日期历史快照或本地日K样本")
        panel, pairs = self._snapshot_store.load_breadth_panel(business_date.isoformat(), include_pairs=True)
        rows = [
            (
                round((current.close / previous.close - 1.0) * 100.0, 6),
                max(0.0, current.amount or 0.0),
            )
            for previous, current in pairs
            if previous.close > 0 and current.close > 0
        ]
        changes = [change for change, _ in rows]
        if not changes:
            raise RuntimeError("历史业务日没有同日期历史快照或本地日K样本")
        warnings = [
            f"历史市场宽度来自本地日K样本，共 {len(changes)} 只，不代表完整全A"
        ]
        limit_up = self._pool_count(
            self._limit_up_loader,
            business_date,
            "涨停池",
            warnings,
        )
        limit_down = self._pool_count(
            self._limit_down_loader,
            business_date,
            "跌停池",
            warnings,
        )
        advance = sum(1 for value in changes if value > 0)
        decline = sum(1 for value in changes if value < 0)
        result = MarketBreadthSnapshot(
            business_date=business_date.isoformat(),
            source_code="LOCAL_DAILY_BAR_PANEL",
            source_family="LOCAL_SNAPSHOT",
            quality_status=QualityStatus.PARTIAL_FRESH,
            retrieved_at=self._now_provider(),
            advance_count=advance,
            decline_count=decline,
            flat_count=len(changes) - advance - decline,
            valid_count=len(changes),
            advance_ratio=advance / len(changes),
            total_amount=sum(current.amount or 0.0 for _, current in pairs),
            limit_up_count=limit_up,
            limit_down_count=limit_down,
            median_change_pct=statistics.median(changes),
            return_distribution=_return_distribution(changes),
            volume_pressure=_volume_pressure(rows),
            warnings=warnings,
        )
        self._attach_historical_internals(result, business_date, warnings, panel=panel)
        return self._persist(result)

    def _fetch_online(self, business_date: date) -> MarketBreadthSnapshot:
        warnings: list[str] = []
        try:
            if self._tencent_loader is not None:
                try:
                    frame = self._tencent_loader(business_date)
                    rows = self._normalize(frame, "TENCENT")
                    warnings.extend(frame.attrs.get("warnings", []))
                    source_code = "TENCENT_BATCH_A_SPOT"
                    source_family = "TENCENT"
                    quality = QualityStatus.PARTIAL_FRESH if frame.attrs.get("partial") else QualityStatus.FRESH_PRIMARY
                    return self._online_result(business_date, rows, source_code, source_family, quality, warnings)
                except sqlite3.Error:
                    raise
                except Exception as error:
                    warnings.append("腾讯批量行情暂不可用，尝试东方财富：" + _message(error))
            rows = self._normalize(self._eastmoney_loader(), "EASTMONEY")
            source_code = "AKSHARE_EASTMONEY_A_SPOT"
            source_family = "EASTMONEY"
            quality = QualityStatus.FRESH_FALLBACK if self._tencent_loader is not None else QualityStatus.FRESH_PRIMARY
        except sqlite3.Error:
            raise
        except Exception as primary_error:
            warnings.append(f"东方财富全A行情不可用，已切换新浪：{_message(primary_error)}")
            rows = self._normalize(self._sina_loader(), "SINA")
            source_code = "AKSHARE_SINA_A_SPOT"
            source_family = "SINA"
            quality = QualityStatus.FRESH_FALLBACK
        if not rows:
            raise RuntimeError("全A行情没有有效股票")

        return self._online_result(business_date, rows, source_code, source_family, quality, warnings)

    def _online_result(self, business_date, rows, source_code, source_family, quality, warnings):
        limit_up = self._pool_count(
            self._limit_up_loader,
            business_date,
            "涨停池",
            warnings,
        )
        limit_down = self._pool_count(
            self._limit_down_loader,
            business_date,
            "跌停池",
            warnings,
        )
        if limit_up is None or limit_down is None:
            quality = QualityStatus.PARTIAL_FRESH

        changes = [row[0] for row in rows]
        advance = sum(1 for value in changes if value > 0)
        decline = sum(1 for value in changes if value < 0)
        flat = len(changes) - advance - decline
        result = MarketBreadthSnapshot(
            business_date=business_date.isoformat(),
            source_code=source_code,
            source_family=source_family,
            quality_status=quality,
            retrieved_at=self._now_provider(),
            advance_count=advance,
            decline_count=decline,
            flat_count=flat,
            valid_count=len(rows),
            advance_ratio=advance / len(rows),
            total_amount=sum(row[1] for row in rows),
            limit_up_count=limit_up,
            limit_down_count=limit_down,
            median_change_pct=statistics.median(changes),
            return_distribution=_return_distribution(changes),
            volume_pressure=_volume_pressure(rows),
            warnings=warnings,
        )
        self._attach_historical_internals(result, business_date, warnings)
        return result

    def _daily_internals(self, day: date, panel) -> _DailyInternals:
        # Cache only compact indicators. Spot prices and limit-up/down pools always come from this request.
        use_cache = panel is None
        revision = self._snapshot_store.daily_bar_revision() if use_cache else -1
        if use_cache:
            cached = self._last_internals
            if cached is not None and cached.day == day and cached.revision == revision:
                return cached
            panel, _ = self._snapshot_store.load_breadth_panel(day.isoformat())
        history = _market_internal_history(panel)
        counts = {window: _trend_valid_count(panel, day, window) for window in (20, 60, 120, 250)}
        result = _DailyInternals(day, revision, history, counts)
        if use_cache and self._snapshot_store.daily_bar_revision() == revision:
            self._last_internals = result
        return result

    def _attach_historical_internals(
        self,
        snapshot: MarketBreadthSnapshot,
        business_date: date,
        warnings: list[str],
        *,
        panel=None,
    ) -> None:
        if self._snapshot_store is None:
            warnings.append("本地全A日K面板不可用，趋势宽度与历史轨迹暂缺")
            return
        internals = self._daily_internals(business_date, panel)
        history = internals.history
        snapshot.history = [point.model_copy(deep=True) for point in history]
        current = next(
            (
                point
                for point in reversed(history)
                if point.business_date == business_date.isoformat()
            ),
            None,
        )
        if current is None:
            warnings.append("当日日K面板尚未完整入库，趋势宽度与历史型指标暂缺")
            return
        snapshot.trend_breadth = MarketTrendBreadth(
            ma20_ratio=current.ma20_ratio,
            ma20_valid_count=internals.counts[20],
            ma60_ratio=current.ma60_ratio,
            ma60_valid_count=internals.counts[60],
            ma120_ratio=current.ma120_ratio,
            ma120_valid_count=internals.counts[120],
            ma250_ratio=current.ma250_ratio,
            ma250_valid_count=internals.counts[250],
        )
        snapshot.new_high_low = MarketNewHighLow(
            high20_count=current.new_high20_count,
            low20_count=current.new_low20_count,
            valid20_count=internals.counts[20],
            high60_count=current.new_high60_count,
            low60_count=current.new_low60_count,
            valid60_count=internals.counts[60],
            high250_count=current.new_high250_count,
            low250_count=current.new_low250_count,
            valid250_count=internals.counts[250],
        )
        snapshot.net_advances = current.net_advances
        snapshot.advance_decline_line = current.advance_decline_line
        snapshot.breadth_momentum = MarketBreadthMomentum(
            mcclellan_oscillator=current.mcclellan_oscillator,
            breadth_thrust_ratio=current.breadth_thrust_ratio,
            status=_momentum_status(history),
        )

    def _normalize(self, frame: Any, family: str) -> list[tuple[float, float]]:
        rows: list[tuple[float, float]] = []
        if frame is None or not hasattr(frame, "iterrows"):
            raise RuntimeError(f"{family} 全A行情响应不是表格")
        for _, row in frame.iterrows():
            code = _first(row, "代码", "code", "symbol")
            price = _number(_first(row, "最新价", "trade", "price"))
            change = _number(_first(row, "涨跌幅", "changepercent", "change_pct"))
            amount = _number(_first(row, "成交额", "amount"))
            if not _valid_code(code) or price is None or price <= 0 or change is None:
                continue
            rows.append((change, max(0.0, amount or 0.0)))
        if not rows:
            raise RuntimeError(f"{family} 全A行情没有有效股票")
        return rows

    def _pool_count(
        self,
        loader: PoolLoader,
        business_date: date,
        label: str,
        warnings: list[str],
    ) -> int | None:
        try:
            frame = loader(business_date.strftime("%Y%m%d"))
            if frame is None or not hasattr(frame, "index"):
                raise RuntimeError("响应不是表格")
            return len(frame.index)
        except Exception as error:
            warnings.append(f"东方财富{label}不可用：{_message(error)}")
            return None

    @staticmethod
    def _load_eastmoney() -> Any:
        import akshare as ak

        return ak.stock_zh_a_spot_em()

    @staticmethod
    def _load_sina() -> Any:
        import akshare as ak

        return ak.stock_zh_a_spot()

    @staticmethod
    def _load_limit_up(value: str) -> Any:
        import akshare as ak

        return ak.stock_zt_pool_em(date=value)

    @staticmethod
    def _load_limit_down(value: str) -> Any:
        import akshare as ak

        return ak.stock_zt_pool_dtgc_em(date=value)

    @staticmethod
    def _load_calendar() -> Any:
        import akshare as ak

        return ak.tool_trade_date_hist_sina()

    def latest_trade_date(self) -> date:
        frame = self._calendar_loader()
        if frame is None or not hasattr(frame, "iterrows"):
            raise RuntimeError("交易日历响应不是表格，禁止使用当前现货回填历史日期")
        maximum = self._today_provider()
        values: list[date] = []
        for _, row in frame.iterrows():
            value = _date_value(_first(row, "trade_date", "交易日期", "日期"))
            if value is not None and value <= maximum:
                values.append(value)
        if not values:
            raise RuntimeError("交易日历没有有效日期，禁止使用当前现货回填历史日期")
        return max(values)


def _first(row: Any, *names: str) -> object:
    for name in names:
        if name in row:
            value = row.get(name)
            if value is not None:
                return value
    return None


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _date_value(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (TypeError, ValueError):
        return None


def _valid_code(value: object) -> bool:
    text = str(value).strip().lower() if value is not None else ""
    if text.startswith(("sh", "sz", "bj")):
        text = text[2:]
    return len(text) == 6 and text.isdigit()


def _message(error: Exception) -> str:
    return str(error) or type(error).__name__


def _shanghai_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Shanghai"))


_DISTRIBUTION_BUCKETS = (
    ("DOWN_7", "≤ -7%", None, -7.0),
    ("DOWN_3_7", "-7% ~ -3%", -7.0, -3.0),
    ("DOWN_0_3", "-3% ~ 0", -3.0, 0.0),
    ("FLAT", "0", 0.0, 0.0),
    ("UP_0_3", "0 ~ 3%", 0.0, 3.0),
    ("UP_3_7", "3% ~ 7%", 3.0, 7.0),
    ("UP_7", "≥ 7%", 7.0, None),
)


def _return_distribution(
    changes: list[float],
) -> list[MarketReturnDistributionBucket]:
    counts = {code: 0 for code, _, _, _ in _DISTRIBUTION_BUCKETS}
    for value in changes:
        if value <= -7.0:
            counts["DOWN_7"] += 1
        elif value <= -3.0:
            counts["DOWN_3_7"] += 1
        elif value < 0.0:
            counts["DOWN_0_3"] += 1
        elif value == 0.0:
            counts["FLAT"] += 1
        elif value < 3.0:
            counts["UP_0_3"] += 1
        elif value < 7.0:
            counts["UP_3_7"] += 1
        else:
            counts["UP_7"] += 1
    total = max(1, len(changes))
    return [
        MarketReturnDistributionBucket(
            code=code,
            label=label,
            lower_bound=lower,
            upper_bound=upper,
            count=counts[code],
            ratio=counts[code] / total,
        )
        for code, label, lower, upper in _DISTRIBUTION_BUCKETS
    ]


def _market_internal_history(
    panel: dict[str, list[Any]],
) -> list[MarketInternalHistoryPoint]:
    all_dates = sorted({bar.trade_date for bars in panel.values() for bar in bars})
    target_dates = set(all_dates[-60:])
    aggregates: dict[str, dict[str, Any]] = {
        trade_date: {
            "changes": [],
            "amount": 0.0,
            "advance_amount": 0.0,
            "decline_amount": 0.0,
            "flat_amount": 0.0,
            "above": {20: 0, 60: 0, 120: 0, 250: 0},
            "valid": {20: 0, 60: 0, 120: 0, 250: 0},
            "high": {20: 0, 60: 0, 250: 0},
            "low": {20: 0, 60: 0, 250: 0},
        }
        for trade_date in target_dates
    }
    for bars in panel.values():
        closes = [bar.close for bar in bars]
        prefix = [0.0]
        for close in closes:
            prefix.append(prefix[-1] + close)
        for index, bar in enumerate(bars):
            if index == 0 or bar.trade_date not in target_dates:
                continue
            previous = closes[index - 1]
            if previous <= 0 or bar.close <= 0:
                continue
            aggregate = aggregates[bar.trade_date]
            change = (bar.close / previous - 1.0) * 100.0
            amount = max(0.0, bar.amount or 0.0)
            aggregate["changes"].append(change)
            aggregate["amount"] += amount
            if change > 0:
                aggregate["advance_amount"] += amount
            elif change < 0:
                aggregate["decline_amount"] += amount
            else:
                aggregate["flat_amount"] += amount
            for window in (20, 60, 120, 250):
                if index + 1 < window:
                    continue
                start = index + 1 - window
                average = (prefix[index + 1] - prefix[start]) / window
                aggregate["valid"][window] += 1
                if bar.close > average:
                    aggregate["above"][window] += 1
            for window in (20, 60, 250):
                if index + 1 < window:
                    continue
                start = index + 1 - window
                window_closes = closes[start:index + 1]
                if bar.close >= max(window_closes):
                    aggregate["high"][window] += 1
                if bar.close <= min(window_closes):
                    aggregate["low"][window] += 1

    values: list[MarketInternalHistoryPoint] = []
    rolling_net: deque[int] = deque(maxlen=60)
    net_ema19: float | None = None
    net_ema39: float | None = None
    thrust_ema10: float | None = None
    for trade_date in sorted(aggregates):
        aggregate = aggregates[trade_date]
        changes = aggregate["changes"]
        if not changes:
            continue
        advance = sum(1 for value in changes if value > 0)
        decline = sum(1 for value in changes if value < 0)
        flat = len(changes) - advance - decline
        net_advances = advance - decline
        rolling_net.append(net_advances)
        net_ema19 = _ema(net_ema19, float(net_advances), 19)
        net_ema39 = _ema(net_ema39, float(net_advances), 39)
        participation = _ratio(advance, advance + decline)
        if participation is not None:
            thrust_ema10 = _ema(thrust_ema10, participation, 10)
        pressure = _volume_pressure([
            (1.0, aggregate["advance_amount"]),
            (-1.0, aggregate["decline_amount"]),
            (0.0, aggregate["flat_amount"]),
        ], advance_count=advance, decline_count=decline)
        values.append(MarketInternalHistoryPoint(
            business_date=trade_date,
            advance_count=advance,
            decline_count=decline,
            flat_count=flat,
            valid_count=len(changes),
            advance_ratio=advance / len(changes),
            total_amount=aggregate["amount"],
            median_change_pct=statistics.median(changes),
            ma20_ratio=_ratio(aggregate["above"][20], aggregate["valid"][20]),
            ma60_ratio=_ratio(aggregate["above"][60], aggregate["valid"][60]),
            ma120_ratio=_ratio(aggregate["above"][120], aggregate["valid"][120]),
            ma250_ratio=_ratio(aggregate["above"][250], aggregate["valid"][250]),
            new_high20_count=aggregate["high"][20],
            new_low20_count=aggregate["low"][20],
            new_high60_count=aggregate["high"][60],
            new_low60_count=aggregate["low"][60],
            new_high250_count=aggregate["high"][250],
            new_low250_count=aggregate["low"][250],
            net_advances=net_advances,
            advance_decline_line=sum(rolling_net),
            advance_amount=pressure.advance_amount,
            decline_amount=pressure.decline_amount,
            flat_amount=pressure.flat_amount,
            advance_amount_ratio=pressure.advance_amount_ratio,
            net_advancing_amount=pressure.net_advancing_amount,
            trin=pressure.trin,
            mcclellan_oscillator=net_ema19 - net_ema39,
            breadth_thrust_ratio=thrust_ema10,
        ))
    return values


def _trend_valid_count(
    panel: dict[str, list[Any]],
    business_date: date,
    window: int,
) -> int:
    target = business_date.isoformat()
    return sum(
        1
        for bars in panel.values()
        if len(bars) >= window and bars[-1].trade_date == target
    )


def _ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else numerator / denominator


def _volume_pressure(
    rows: list[tuple[float, float]],
    advance_count: int | None = None,
    decline_count: int | None = None,
) -> MarketVolumePressure:
    advance_amount = sum(amount for change, amount in rows if change > 0)
    decline_amount = sum(amount for change, amount in rows if change < 0)
    flat_amount = sum(amount for change, amount in rows if change == 0)
    advances = advance_count
    if advances is None:
        advances = sum(1 for change, _ in rows if change > 0)
    declines = decline_count
    if declines is None:
        declines = sum(1 for change, _ in rows if change < 0)
    directional_amount = advance_amount + decline_amount
    advance_amount_ratio = (
        None if directional_amount == 0 else advance_amount / directional_amount
    )
    trin = None
    if advances > 0 and declines > 0 and advance_amount > 0 and decline_amount > 0:
        trin = (advances / declines) / (advance_amount / decline_amount)
    return MarketVolumePressure(
        advance_amount=advance_amount,
        decline_amount=decline_amount,
        flat_amount=flat_amount,
        advance_amount_ratio=advance_amount_ratio,
        net_advancing_amount=advance_amount - decline_amount,
        trin=trin,
    )


def _ema(previous: float | None, current: float, period: int) -> float:
    if previous is None:
        return current
    alpha = 2.0 / (period + 1.0)
    return previous + alpha * (current - previous)


def _momentum_status(history: list[MarketInternalHistoryPoint]) -> str:
    if not history:
        return "UNAVAILABLE"
    current = history[-1]
    thrust = current.breadth_thrust_ratio
    oscillator = current.mcclellan_oscillator
    if thrust is None or oscillator is None:
        return "UNAVAILABLE"
    recent = [
        point.breadth_thrust_ratio
        for point in history[-10:]
        if point.breadth_thrust_ratio is not None
    ]
    if thrust >= 0.615 and recent and min(recent) <= 0.4:
        return "BULLISH_THRUST"
    if thrust >= 0.52 and oscillator > 0:
        return "RECOVERING"
    if thrust <= 0.4 and oscillator < 0:
        return "WEAKENING"
    return "NEUTRAL"
