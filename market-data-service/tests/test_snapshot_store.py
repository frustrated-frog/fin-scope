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
