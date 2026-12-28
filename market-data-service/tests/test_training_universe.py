from contextlib import closing, contextmanager
from datetime import datetime
import sqlite3
from unittest.mock import Mock

import pytest

from finscope_market_data.models import DailyBar, DataCapability, DataEnvelope, QualityStatus, StockSymbol
from finscope_market_data.snapshot_store import SnapshotStore
from finscope_market_data.forecast.training_universe import TrainingUniverseBusy, load_training_universe
from test_joint_dataset import histories


def test_training_pool_ignores_budget_keeps_required_and_truncates_future(tmp_path):
    store = SnapshotStore(tmp_path / 'market.db')
    data = histories(400, 4)
    for code, bars in data.items():
        store.save(DataEnvelope[list[DailyBar]](capability=DataCapability.DAILY_BARS,
            symbol=bars[0].symbol, retrieved_at=datetime(2026, 9, 7),
            quality_status=QualityStatus.FRESH_PRIMARY, data=bars))
    as_of = data['000001'][-11].trade_date
    result = load_training_universe(store, as_of=as_of, required_codes={'000004'}, max_symbols=2)
    assert '000004' in result and len(result) == 2
    assert all(b[-1].trade_date == as_of for b in result.values())
    result_again = load_training_universe(store, as_of=as_of, required_codes={'000004'}, max_symbols=2)
    assert result == result_again
    assert not load_training_universe(store, as_of=data['000001'][100].trade_date, max_symbols=2)


def test_index_and_invalid_equity_prefix_cannot_enter_training(tmp_path):
    store = SnapshotStore(tmp_path / 'market.db')
    bars = histories(400)['000001']
    symbol = StockSymbol(code='000300', market='SH')
    store.save(DataEnvelope[list[DailyBar]](capability=DataCapability.DAILY_BARS, symbol=symbol,
        retrieved_at=datetime(2026, 9, 7), quality_status=QualityStatus.FRESH_PRIMARY,
        data=[bar.model_copy(update={'symbol': symbol}) for bar in bars]))
    assert not load_training_universe(store, as_of=bars[-1].trade_date)


def test_training_pool_retries_only_the_contended_symbol_after_a_real_write_lock(tmp_path, monkeypatch):
    store = SnapshotStore(tmp_path / 'market.db')
    data = histories(400, 2)
    for bars in data.values():
        store.save(DataEnvelope[list[DailyBar]](capability=DataCapability.DAILY_BARS,
            symbol=bars[0].symbol, retrieved_at=datetime(2026, 9, 7),
            quality_status=QualityStatus.FRESH_PRIMARY, data=bars))
    as_of = data['000001'][-11].trade_date
    expected = load_training_universe(store, as_of=as_of, required_codes={'000001'})
    reads = []
    connect, history = store._connect, store.daily_history_as_of

    @contextmanager
    def short_wait():
        with connect() as db:
            db.execute('PRAGMA busy_timeout=1')
            yield db

    with closing(sqlite3.connect(store.path)) as writer:
        def read(key, through):
            reads.append((key, through))
            if len(reads) == 2:
                writer.execute('BEGIN EXCLUSIVE')
            return history(key, through)

        monkeypatch.setattr(store, '_connect', short_wait)
        monkeypatch.setattr(store, 'daily_history_as_of', read)
        monkeypatch.setattr('finscope_market_data.forecast.training_universe.sleep', lambda _: writer.rollback())
        actual = load_training_universe(store, as_of=as_of, required_codes={'000001'})
    assert actual == expected
    assert reads == [('SZ:000001', as_of), ('SZ:000002', as_of), ('SZ:000002', as_of)]


def test_training_pool_shares_retries_and_never_returns_a_partial_pool(monkeypatch):
    busy = sqlite3.OperationalError('busy')
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT
    locked = sqlite3.OperationalError('locked')
    locked.sqlite_errorcode = sqlite3.SQLITE_LOCKED_SHAREDCACHE
    bars = histories(400, 2)['000001']
    store = Mock(spec=SnapshotStore)
    store.daily_bar_symbols.side_effect = [busy, ['SZ:000001', 'SZ:000002']]
    store.daily_history_as_of.side_effect = [bars, locked, busy]
    delays = []
    monkeypatch.setattr('finscope_market_data.forecast.training_universe.sleep', delays.append)
    with pytest.raises(TrainingUniverseBusy) as failed:
        load_training_universe(store, as_of=bars[-1].trade_date, required_codes={'000001'})
    assert failed.value.__cause__ is busy
    assert store.daily_bar_symbols.call_count == 2
    assert store.daily_history_as_of.call_count == 3
    assert len(delays) == 2


def test_training_pool_does_not_retry_unrelated_sql_errors(tmp_path, monkeypatch):
    path = tmp_path / 'uninitialized.db'
    path.touch()
    store = SnapshotStore(path, read_only=True)
    monkeypatch.setattr('finscope_market_data.forecast.training_universe.sleep', pytest.fail)
    with pytest.raises(sqlite3.OperationalError, match='no such table'):
        load_training_universe(store, as_of='2026-12-28')
