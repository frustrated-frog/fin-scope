from __future__ import annotations

from datetime import datetime
from finscope_market_data.discovery.daily_matrix import local
from contextlib import closing, contextmanager
import json
import sqlite3
from math import isfinite
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from finscope_market_data.models import (
    CapitalFlowData,
    CorporateActionsData,
    DailyBar,
    DataCapability,
    DataEnvelope,
    FinancialStatementsData,
    MarketBreadthSnapshot,
    MinutePriceBar,
    StockProfile,
    StockQuote,
    StockSymbol,
    StockValuationSnapshot,
)


PAYLOAD_MODELS: dict[DataCapability, Any] = {
    DataCapability.QUOTE: StockQuote,
    DataCapability.DAILY_BARS: list[DailyBar],
    DataCapability.MINUTE_BARS: list[MinutePriceBar],
    DataCapability.CAPITAL_FLOW: CapitalFlowData,
    DataCapability.PROFILE: StockProfile,
    DataCapability.FINANCIAL_STATEMENTS: FinancialStatementsData,
    DataCapability.VALUATION_SNAPSHOT: StockValuationSnapshot,
    DataCapability.CORPORATE_ACTIONS: CorporateActionsData,
}


class SnapshotStore:
    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        if read_only:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS market_data_snapshot (
                    capability TEXT NOT NULL,
                    symbol_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (capability, symbol_key)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS market_breadth_snapshot (
                    business_date TEXT NOT NULL PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

            connection.executescript("""
                CREATE TABLE IF NOT EXISTS market_data_scoped_snapshot (
                    capability TEXT NOT NULL, symbol_key TEXT NOT NULL, request_scope TEXT NOT NULL,
                    payload_json TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (capability, symbol_key, request_scope)
                );
                CREATE TABLE IF NOT EXISTS daily_bar_revision (
                    id INTEGER PRIMARY KEY CHECK (id=1), revision INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO daily_bar_revision VALUES (1, 0);
                CREATE TRIGGER IF NOT EXISTS daily_bar_insert AFTER INSERT ON market_data_snapshot
                WHEN NEW.capability='DAILY_BARS' BEGIN
                    UPDATE daily_bar_revision SET revision=revision+1 WHERE id=1;
                END;
                CREATE TRIGGER IF NOT EXISTS daily_bar_update AFTER UPDATE ON market_data_snapshot
                WHEN OLD.capability='DAILY_BARS' OR NEW.capability='DAILY_BARS' BEGIN
                    UPDATE daily_bar_revision SET revision=revision+1 WHERE id=1;
                END;
                CREATE TRIGGER IF NOT EXISTS daily_bar_delete AFTER DELETE ON market_data_snapshot
                WHEN OLD.capability='DAILY_BARS' BEGIN
                    UPDATE daily_bar_revision SET revision=revision+1 WHERE id=1;
                END;
                CREATE TABLE IF NOT EXISTS daily_research_cache (
                    business_date TEXT PRIMARY KEY, algorithm TEXT NOT NULL,
                    revision INTEGER NOT NULL, payload_json TEXT NOT NULL
                );
            """)

    def daily_bar_revision(self) -> int:
        with self._connect() as connection:
            return connection.execute("SELECT revision FROM daily_bar_revision WHERE id=1").fetchone()[0]

    def load_research_cache(self, business_date: str, algorithm: str, revision: int) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM daily_research_cache WHERE business_date=? AND algorithm=? AND revision=?",
                (business_date, algorithm, revision),
            ).fetchone()
        return row[0] if row else None

    def save_research_cache(self, business_date: str, algorithm: str, revision: int, payload: str) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute("SELECT revision FROM daily_bar_revision WHERE id=1").fetchone()[0]
            if current != revision:
                return
            connection.execute(
                "INSERT INTO daily_research_cache VALUES (?, ?, ?, ?) "
                "ON CONFLICT(business_date) DO UPDATE SET algorithm=excluded.algorithm, "
                "revision=excluded.revision, payload_json=excluded.payload_json",
                (business_date, algorithm, revision, payload),
            )
            connection.execute(
                "DELETE FROM daily_research_cache WHERE business_date NOT IN "
                "(SELECT business_date FROM daily_research_cache ORDER BY business_date DESC LIMIT 20)"
            )

    def save(self, envelope: DataEnvelope[Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO market_data_snapshot(capability, symbol_key, payload_json, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(capability, symbol_key) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (
                    envelope.capability.value,
                    envelope.symbol.cache_key,
                    envelope.model_dump_json(),
                ),
            )

    def load(
        self,
        capability: DataCapability,
        symbol: StockSymbol,
    ) -> DataEnvelope[Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM market_data_snapshot WHERE capability=? AND symbol_key=?",
                (capability.value, symbol.cache_key),
            ).fetchone()
        if row is None:
            return None
        envelope_type = DataEnvelope[PAYLOAD_MODELS[capability]]
        return envelope_type.model_validate_json(row[0])

    def save_scoped(self, envelope: DataEnvelope[Any], scope: str, *, keep_newest: bool = False) -> None:
        # Two overlapping polls can finish out of order. Compare fact times atomically
        # in SQLite, allowing revisions to the same bar and ignoring receipt order.
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO market_data_scoped_snapshot VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(capability,symbol_key,request_scope) DO UPDATE SET "
                "payload_json=excluded.payload_json, updated_at=CURRENT_TIMESTAMP "
                "WHERE NOT ? OR julianday(json_extract(excluded.payload_json,'$.as_of')) >= "
                "coalesce(julianday(json_extract(market_data_scoped_snapshot.payload_json,'$.as_of')),0)",
                (envelope.capability.value, envelope.symbol.cache_key, scope, envelope.model_dump_json(), keep_newest))
            connection.execute(
                "DELETE FROM market_data_scoped_snapshot WHERE capability=? AND symbol_key=? "
                "AND request_scope NOT IN (SELECT request_scope FROM market_data_scoped_snapshot "
                "WHERE capability=? AND symbol_key=? ORDER BY updated_at DESC,request_scope DESC LIMIT 32)",
                (envelope.capability.value,envelope.symbol.cache_key,envelope.capability.value,envelope.symbol.cache_key))

    def load_scoped(self, capability: DataCapability, symbol: StockSymbol, scope: str):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM market_data_scoped_snapshot "
                "WHERE capability=? AND symbol_key=? AND request_scope=?",
                (capability.value,symbol.cache_key,scope)).fetchone()
        return DataEnvelope[PAYLOAD_MODELS[capability]].model_validate_json(row[0]) if row else None

    def save_market_breadth(self, snapshot: MarketBreadthSnapshot) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO market_breadth_snapshot(business_date, payload_json, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(business_date) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (snapshot.business_date, snapshot.model_dump_json()),
            )

    def observed_breadth(self, first: str, last: str) -> list[tuple[str, str, float]]:
        with self._connect() as connection:
            return connection.execute("""
                SELECT business_date, json_extract(payload_json,'$.retrieved_at'), json_extract(payload_json,'$.advance_ratio')
                FROM market_breadth_snapshot WHERE business_date BETWEEN ? AND ?
                    AND json_extract(payload_json,'$.quality_status') IN ('FRESH_PRIMARY','FRESH_FALLBACK')
                    AND json_extract(payload_json,'$.valid_count') > 0
                ORDER BY business_date
                """, (first, last)).fetchall()

    def load_market_breadth(
        self,
        business_date: str,
    ) -> MarketBreadthSnapshot | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM market_breadth_snapshot WHERE business_date=?",
                (business_date,),
            ).fetchone()
        if row is None:
            return None
        try:
            return MarketBreadthSnapshot.model_validate_json(row[0])
        except ValueError:
            return None

    def daily_bar_count(self, symbol: StockSymbol) -> int:
        # Count the persisted array even if an individual bar cannot be parsed.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT json_array_length(CASE WHEN json_valid(payload_json) THEN payload_json "
                "ELSE '{}' END, '$.data') FROM market_data_snapshot WHERE capability=? AND symbol_key=?",
                (DataCapability.DAILY_BARS.value, symbol.cache_key),
            ).fetchone()
        return (row[0] or 0) if row else 0

    def daily_bar_symbols(self) -> list[str]:
        with self._connect() as connection:
            return [row[0] for row in connection.execute(
                "SELECT symbol_key FROM market_data_snapshot WHERE capability=? ORDER BY symbol_key LIMIT 10000",
                (DataCapability.DAILY_BARS.value,),
            )]

    def daily_history_as_of(self, symbol_key: str, as_of: str, limit: int = 1061) -> list[DailyBar]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT bar.value FROM market_data_snapshot, json_each(payload_json, '$.data') AS bar "
                "WHERE capability=? AND symbol_key=? AND json_extract(bar.value, '$.trade_date')<=? "
                "ORDER BY json_extract(bar.value, '$.trade_date') DESC LIMIT ?",
                (DataCapability.DAILY_BARS.value, symbol_key, as_of, max(1, min(limit, 5000))),
            ).fetchall()
        return [DailyBar.model_validate_json(row[0]) for row in reversed(rows)]

    def research_prices(self, symbols: set[str], first: str, last: str, *, as_of=None) -> dict:
        """Read a bounded date range for the requested universe in one SQLite snapshot."""
        prices = {}
        keys = sorted(symbols)
        with self._connect() as connection:
            connection.execute("BEGIN")
            for offset in range(0, len(keys), 400):
                batch = keys[offset:offset + 400]
                slots = ",".join("?" for _ in batch)
                rows = connection.execute(
                    f"SELECT symbol_key,payload_json FROM market_data_snapshot WHERE capability=? AND symbol_key IN ({slots})",
                    [DataCapability.DAILY_BARS.value, *batch],
                )
                for key, raw in rows:
                    history = {}
                    envelope = json.loads(raw)
                    if as_of is not None:
                        received = envelope.get("retrieved_at")
                        if not received or local(datetime.fromisoformat(received)) > local(as_of):
                            continue
                    for bar in envelope["data"]:
                        day = bar["trade_date"]
                        if not first <= day <= last:
                            continue
                        if day in history or not bar.get("is_complete"):
                            history[day] = None
                            continue
                        history[day] = (bar.get("open"), bar.get("close"), bar.get("adjustment"),
                                        bar.get("volume"), bar.get("amount"))
                    prices[key] = history
        return prices

    def load_daily_bar_panel(
        self,
        business_date: str,
        max_bars_per_symbol: int = 320,
        max_symbols: int = 10000,
        warnings: list[str] | None = None,
    ) -> dict[str, list[DailyBar]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                WITH snapshots AS (
                    SELECT symbol_key, payload_json
                    FROM market_data_snapshot
                    WHERE capability=?
                    ORDER BY symbol_key
                    LIMIT ?
                ), bars AS (
                    SELECT symbol_key,
                           json_extract(bar.value, '$.trade_date') AS trade_date,
                           bar.value AS bar_json
                    FROM snapshots,
                         json_each(payload_json, '$.data') AS bar
                    WHERE json_extract(bar.value, '$.trade_date')<=?
                ), ranked AS (
                    SELECT symbol_key, trade_date, bar_json,
                           row_number() OVER (
                               PARTITION BY symbol_key ORDER BY trade_date DESC
                           ) AS position
                    FROM bars
                )
                SELECT symbol_key, bar_json
                FROM ranked
                WHERE position<=?
                ORDER BY symbol_key, trade_date
                """,
                (
                    DataCapability.DAILY_BARS.value,
                    min(max(max_symbols, 1), 10000),
                    business_date,
                    max_bars_per_symbol,
                ),
            ).fetchall()
        panel: dict[str, list[DailyBar]] = {}
        invalid_count = 0
        for symbol_key, bar_json in rows:
            symbol_bars = panel.setdefault(symbol_key, [])
            try:
                bar = DailyBar.model_validate_json(bar_json)
            except ValidationError:
                invalid_count += 1
                continue
            if not all(isfinite(value) for value in (
                bar.open, bar.high, bar.low, bar.close, bar.volume
            )):
                invalid_count += 1
                continue
            symbol_bars.append(bar)
        if invalid_count and warnings is not None:
            warnings.append(f"本地日线包含{invalid_count}条无效记录，已跳过；相关收益窗口按缺失处理。")
        return panel

    def load_daily_bar_pairs(
        self,
        business_date: str,
    ) -> list[tuple[DailyBar, DailyBar]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                WITH bars AS (
                    SELECT symbol_key,
                           json_extract(bar.value, '$.trade_date') AS trade_date,
                           bar.value AS bar_json
                    FROM market_data_snapshot,
                         json_each(payload_json, '$.data') AS bar
                    WHERE capability=?
                      AND json_extract(bar.value, '$.trade_date')<=?
                ), ranked AS (
                    SELECT symbol_key, trade_date, bar_json,
                           row_number() OVER (
                               PARTITION BY symbol_key ORDER BY trade_date DESC
                           ) AS position
                    FROM bars
                )
                SELECT previous.bar_json, current.bar_json
                FROM ranked AS current
                JOIN ranked AS previous
                  ON previous.symbol_key=current.symbol_key
                 AND previous.position=2
                WHERE current.position=1 AND current.trade_date=?
                ORDER BY current.symbol_key
                """,
                (DataCapability.DAILY_BARS.value, business_date, business_date),
            ).fetchall()
        return [
            (
                DailyBar.model_validate_json(row[0]),
                DailyBar.model_validate_json(row[1]),
            )
            for row in rows
        ]

    def check_ready(self) -> tuple[bool, str]:
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "UPDATE market_data_snapshot SET updated_at=updated_at WHERE 0"
                )
                connection.rollback()
            return True, "UP"
        except sqlite3.Error as error:
            return False, f"SQLITE_{type(error).__name__.upper()}"

    @contextmanager
    def _connect(self):
        target = self.path.resolve().as_uri() + "?mode=ro" if self.read_only else str(self.path)
        with closing(sqlite3.connect(target, timeout=5, uri=self.read_only)) as connection:
            with connection:
                yield connection
