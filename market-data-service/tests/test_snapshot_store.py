from datetime import datetime

from finscope_market_data.models import (
    DailyBar,
    DataCapability,
    DataEnvelope,
    QualityStatus,
    StockSymbol,
)
from finscope_market_data.snapshot_store import SnapshotStore


def _bar(symbol: StockSymbol, trade_date: str, close: float, amount: float) -> DailyBar:
    return DailyBar(
        symbol=symbol,
        trade_date=trade_date,
        open=close,
        high=close,
        low=close,
        close=close,
        volume=100,
        amount=amount,
        adjustment="QFQ",
    )


def test_load_daily_bar_pairs_returns_target_and_previous_trading_bar(tmp_path) -> None:
    store = SnapshotStore(tmp_path / "snapshots.db")
    first = StockSymbol(market="SH", code="600001")
    second = StockSymbol(market="SZ", code="000001")
    for symbol, closes in ((first, (10.0, 11.0)), (second, (20.0, 18.0))):
        store.save(
            DataEnvelope[list[DailyBar]](
                capability=DataCapability.DAILY_BARS,
                symbol=symbol,
                quality_status=QualityStatus.FRESH_FALLBACK,
                source_code="FIXTURE",
                source_family="FIXTURE",
                retrieved_at=datetime(2026, 8, 22, 12, 0),
                data=[
                    _bar(symbol, "2026-08-20", closes[0], 100.0),
                    _bar(symbol, "2026-08-21", closes[1], 200.0),
                ],
            )
        )

    pairs = store.load_daily_bar_pairs("2026-08-21")

    assert len(pairs) == 2
    assert pairs[0][0].trade_date == "2026-08-20"
    assert pairs[0][1].trade_date == "2026-08-21"
    assert sum(pair[1].amount or 0 for pair in pairs) == 400.0


def test_as_of_research_excludes_later_revisions_even_when_bar_date_is_earlier(tmp_path):
    store = SnapshotStore(tmp_path / 'snapshots.db')
    symbol = StockSymbol(market='SH', code='600001')
    store.save(DataEnvelope[list[DailyBar]](capability=DataCapability.DAILY_BARS, symbol=symbol,
        quality_status=QualityStatus.FRESH_FALLBACK, source_code='TEST', source_family='TEST',
        retrieved_at=datetime.fromisoformat('2026-12-09T07:00:00+00:00'),
        data=[_bar(symbol, '2026-12-08', 10, 100)]))
    keys = {symbol.cache_key}
    assert not store.research_prices(keys, '2026-12-01', '2026-12-08', as_of=datetime(2026, 12, 9, 14, 45))
    assert store.research_prices(keys, '2026-12-01', '2026-12-08', as_of=datetime(2026, 12, 9, 15, 10))


def test_research_read_only_does_not_create_or_migrate_database(tmp_path):
    import sqlite3
    import pytest

    path = tmp_path / "empty.db"
    store = SnapshotStore(path, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        store.daily_bar_revision()
    assert not path.exists()
    SnapshotStore(path)
    assert store.daily_bar_revision() == 0
    with store._connect() as db, pytest.raises(sqlite3.OperationalError):
        db.execute("UPDATE daily_bar_revision SET revision=1")


def _save_history(store, symbol, bars):
    store.save(DataEnvelope[list[DailyBar]](
        capability=DataCapability.DAILY_BARS, symbol=symbol, quality_status=QualityStatus.FRESH_PRIMARY,
        source_code="TEST", source_family="TEST", retrieved_at=datetime(2026, 12, 28, 16), data=bars,
    ))


def test_panel_selects_dates_before_validation_and_keeps_duplicate_order(tmp_path):
    store = SnapshotStore(tmp_path / "snapshots.db")
    symbol = StockSymbol(market="SH", code="600001")
    _save_history(store, symbol, [
        _bar(symbol, "2026-12-28", 14, 1300), _bar(symbol, "2026-12-22", 9, 900),
        _bar(symbol, "2026-12-24", 11, 1100), _bar(symbol, "2026-12-25", 13, 1200),
        _bar(symbol, "2026-12-24", 12, 1250),
    ])
    day = "2026-12-25"
    observed = store.load_daily_bar_panel(day, max_bars_per_symbol=3)
    assert [bar.close for bar in observed[symbol.cache_key]] == [11, 12, 13]
    projected, pairs = store.load_breadth_panel(day, include_pairs=True)
    assert [bar.close for bar in projected[symbol.cache_key]] == [9, 11, 12, 13]
    assert pairs == store.load_daily_bar_pairs(day)
    assert [(before.close, after.close) for before, after in pairs] == [(11, 13)]
    assert store.load_daily_bar_pairs("2026-12-26") == []
    with store._connect() as db:
        db.execute("UPDATE market_data_snapshot SET payload_json=json_set(payload_json, '$.data[3].close', NULL)")
    warnings = []
    filtered = store.load_daily_bar_panel(day, max_bars_per_symbol=2, warnings=warnings)
    assert [bar.close for bar in filtered[symbol.cache_key]] == [11]
    assert len(warnings) == 1 and "1条无效记录" in warnings[0]
    assert store.load_daily_bar_panel(day, max_bars_per_symbol=0) == {}


def test_live_wal_allows_commit_without_mixing_daily_histories(tmp_path):
    path = tmp_path / "snapshots.db"
    store = SnapshotStore(path)
    reader = SnapshotStore(path, read_only=True)
    assert not reader.enable_concurrent_reads()
    with reader._connect() as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert store.enable_concurrent_reads()
    day = "2026-12-28"
    symbols = [StockSymbol(market="SH", code=f"60000{i}") for i in range(3)]
    for symbol in symbols:
        _save_history(store, symbol, [_bar(symbol, day, 10, 100)])
    revision = reader.daily_bar_revision()
    scan = reader._latest_daily_rows(day, 1, None)
    assert next(scan)[0] == symbols[0].cache_key
    _save_history(store, symbols[-1], [_bar(symbols[-1], day, 15, 100)])
    assert reader.daily_bar_revision() == revision + 1
    assert [rows[0]["close"] for _, rows in scan] == [10, 10]
    panel, pairs = reader.load_breadth_panel(day)
    assert not pairs
    assert panel[symbols[-1].cache_key][0].close == 15


def test_panel_applies_symbol_limit_before_filtering_dates(tmp_path):
    store = SnapshotStore(tmp_path / "snapshots.db")
    for code, day in [("600001", "2026-12-28"), ("600002", "2026-12-25")]:
        symbol = StockSymbol(market="SH", code=code)
        _save_history(store, symbol, [_bar(symbol, day, 10, 100)])
    assert store.load_daily_bar_panel("2026-12-25", max_symbols=1) == {}
    assert list(store.load_daily_bar_panel("2026-12-25", max_symbols=2)) == ["SH:600002"]
