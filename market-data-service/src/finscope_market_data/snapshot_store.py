from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date, datetime
import json
import sqlite3
from math import isfinite
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import TypeAdapter, ValidationError

from finscope_market_data.discovery.daily_matrix import local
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


_DAILY_BARS = TypeAdapter(list[DailyBar])
DAILY_HISTORY_LIMIT = 5000


def _retains_history(raw: str, bars: list[DailyBar]) -> bool:
    """A replacement must be one coherent price series, never a splice of adjustment vintages."""
    try:
        previous = json.loads(raw)["data"]
    except (ValueError, KeyError, TypeError):
        return False
    if not isinstance(previous, list):
        return False
    if not previous:
        return True
    incoming = {bar.trade_date: bar for bar in bars}
    if len(incoming) != len(bars) or len(bars) < len(previous):
        return False
    # At the provider's hard limit, allow rolling off the oldest dates only.
    floor = min(incoming) if len(bars) == DAILY_HISTORY_LIMIT else ""
    for prior in previous:
        if not isinstance(prior, dict) or not isinstance(prior.get("trade_date"), str):
            return False
        day = prior.get("trade_date")
        if day < floor or not prior.get("is_complete", True):
            continue
        bar = incoming.get(day)
        if not bar or not bar.is_complete:
            return False
        if prior.get("adjustment") == "QFQ" and bar.adjustment != "QFQ":
            return False
        amount = prior.get("amount")
        if isinstance(amount, (float, int)) and amount > 0 and not (bar.amount and isfinite(bar.amount) and bar.amount > 0):
            return False
    return True


def snapshot_busy(error: sqlite3.OperationalError) -> bool:
    return (getattr(error, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


class _BreadthBar(NamedTuple):
    trade_date: str
    close: float
    amount: float | None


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

    def enable_concurrent_reads(self) -> bool:
        """Use WAL for the local service. Merely opening an archive never changes its journal."""
        if self.read_only:
            return False
        try:
            with self._connect() as connection:
                return connection.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        except sqlite3.OperationalError as error:
            if not snapshot_busy(error):
                raise
            return False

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

    def save(self, envelope: DataEnvelope[Any]) -> bool:
        key = envelope.capability.value, envelope.symbol.cache_key
        payload = envelope.model_dump_json()
        with self._connect() as connection:
            # Limit-bearing online refreshes share a canonical history. Explicit imports replace the dataset.
            if envelope.capability is DataCapability.DAILY_BARS and envelope.coverage_limit is not None:
                # Recheck under the same write lock, including when different processes fetched concurrently.
                connection.execute("BEGIN IMMEDIATE")
                prior = connection.execute(
                    "SELECT payload_json FROM market_data_snapshot WHERE capability=? AND symbol_key=?", key,
                ).fetchone()
                if prior and not _retains_history(prior[0], envelope.data or []):
                    return False
            saved = connection.execute(
                """
                INSERT INTO market_data_snapshot(capability, symbol_key, payload_json, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(capability, symbol_key) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (*key, payload),
            )
            return saved.rowcount == 1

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
        return self._daily_window(symbol)[0]

    def daily_refresh_limit(self, symbol: StockSymbol, target: date) -> int:
        """Retain the stored date range as new sessions arrive, up to the online history limit."""
        count, requested, last = self._daily_window(symbol)
        try:
            # Calendar days upper-bound the additional bars even after a long break.
            added = max(0, (target - date.fromisoformat(last)).days)
        except (TypeError, ValueError):
            added = 0
        return min(DAILY_HISTORY_LIMIT, max(requested, count + added))

    def _daily_window(self, symbol: StockSymbol) -> tuple[int, int, str | None]:
        # Read coverage even if an individual price cannot be parsed and needs a forced repair.
        with self._connect() as connection:
            row = connection.execute(
                """SELECT json_array_length(payload_json, '$.data'), json_extract(payload_json, '$.coverage_limit'),
                          json_extract(payload_json, '$.data[#-1].trade_date')
                   FROM market_data_snapshot WHERE capability=? AND symbol_key=? AND json_valid(payload_json)""",
                (DataCapability.DAILY_BARS.value, symbol.cache_key),
            ).fetchone()
        if not row:
            return 0, 0, None
        return row[0] or 0, row[1] if isinstance(row[1], int) else 0, row[2]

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

    def _latest_daily_rows(
        self, business_date: str, limit: int, max_symbols: int | None,
    ) -> Iterator[tuple[str, list[dict]]]:
        """One consistent cursor. Rank within each symbol before validating the selected bars."""
        if limit <= 0:
            return
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT symbol_key,payload_json FROM market_data_snapshot "
                "WHERE capability=? ORDER BY symbol_key LIMIT ?",
                (DataCapability.DAILY_BARS.value, -1 if max_symbols is None else min(max(max_symbols, 1), 10000)),
            )
            for symbol_key, payload in rows:
                bars = json.loads(payload).get("data") or []
                eligible = [bar for bar in bars if isinstance(bar, dict)
                            and isinstance(bar.get("trade_date"), str) and bar["trade_date"] <= business_date]
                eligible.sort(key=lambda bar: bar["trade_date"], reverse=True)
                yield symbol_key, eligible[:limit]

    def _daily_histories(
        self, business_date: str, max_bars_per_symbol: int, max_symbols: int,
        warnings: list[str] | None, pairs: list[tuple[DailyBar, DailyBar]] | None = None,
    ) -> Iterator[tuple[str, list[DailyBar]]]:
        invalid_count = 0
        # Pair counts historically cover all symbols. Trend breadth caps its universe before date filtering.
        limit = max_symbols if pairs is None else None
        rows = self._latest_daily_rows(business_date, max_bars_per_symbol, limit)
        for index, (symbol_key, selected) in enumerate(rows):
            if not selected:
                continue
            if pairs is not None:
                self._append_pair(selected, business_date, pairs)
                if index >= max_symbols:
                    continue
            # Preserve both occurrences and their input order on duplicate dates.
            selected.sort(key=lambda bar: bar["trade_date"])
            try:
                bars = _DAILY_BARS.validate_python(selected)
            except ValidationError:
                bars = []
                for raw in selected:
                    try:
                        bars.append(DailyBar.model_validate(raw))
                    except ValidationError:
                        continue
            history = [bar for bar in bars if isfinite(bar.open) and isfinite(bar.high)
                       and isfinite(bar.low) and isfinite(bar.close) and isfinite(bar.volume)]
            invalid_count += len(selected) - len(history)
            yield symbol_key, history
        if invalid_count and warnings is not None:
            warnings.append(f"本地日线包含{invalid_count}条无效记录，已跳过；相关收益窗口按缺失处理。")

    def load_daily_bar_panel(
        self,
        business_date: str,
        max_bars_per_symbol: int = 320,
        max_symbols: int = 10000,
        warnings: list[str] | None = None,
    ) -> dict[str, list[DailyBar]]:
        return dict(self._daily_histories(business_date, max_bars_per_symbol, max_symbols, warnings))

    def load_breadth_panel(
        self, business_date: str, *, include_pairs: bool = False,
    ) -> tuple[dict[str, list[_BreadthBar]], list[tuple[DailyBar, DailyBar]]]:
        """Historical pairs and the trend panel must come from the same read snapshot."""
        pairs = []
        # Only the breadth inputs survive each iteration, not millions of full OHLCV models.
        panel = {
            key: [_BreadthBar(bar.trade_date, bar.close, bar.amount) for bar in history]
            for key, history in self._daily_histories(business_date, 320, 10000, None, pairs if include_pairs else None)
        }
        return panel, pairs

    def load_daily_bar_pairs(self, business_date: str) -> list[tuple[DailyBar, DailyBar]]:
        pairs = []
        for _, selected in self._latest_daily_rows(business_date, 2, None):
            self._append_pair(selected, business_date, pairs)
        return pairs

    @staticmethod
    def _append_pair(selected, business_date, pairs):
        if len(selected) >= 2 and selected[0]["trade_date"] == business_date:
            pairs.append((DailyBar.model_validate(selected[1]), DailyBar.model_validate(selected[0])))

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
