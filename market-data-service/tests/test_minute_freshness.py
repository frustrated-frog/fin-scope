"""A label alone does not prove the live strategy received a closed five-minute bar."""
import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zlib import decompress

import pytest
from test_paper_lab import RULE

from finscope_market_data.models import (
    DataCapability,
    DataEnvelope,
    MinutePriceBar,
    QualityStatus,
    StockSymbol,
)
from finscope_market_data.paper import decision_inputs, minute_poll, minute_review
from finscope_market_data.paper import lab as module
from finscope_market_data.paper.engine import INTERVAL
from finscope_market_data.paper.lab import PaperLab, Research

END = datetime.fromisoformat("2026-12-25T14:05:00+08:00")
FRESH = QualityStatus.FRESH_PRIMARY
BACKUP = QualityStatus.FRESH_FALLBACK
STALE = QualityStatus.STALE_FALLBACK
A = StockSymbol(code="600000", market="SH")
B = StockSymbol(code="000001", market="SZ")


def bar(symbol=A, end=END, price=10):
    return MinutePriceBar(
        symbol=symbol, observed_at=end, frequency_minutes=5, volume=100000,
        open=10, high=11, low=9, close=price,
    )


def response(symbol, now, quality, bars):
    return DataEnvelope(
        capability=DataCapability.MINUTE_BARS, symbol=symbol, source_code="TEST", source_family="TEST",
        retrieved_at=now.astimezone(UTC), quality_status=quality, data=bars,
    )


def account(lab, symbols):
    spec = Research(
        rule=RULE, pool="WATCHLIST", source="snapshot", capital=10000,
        codes=[symbol.code for symbol in symbols], origin="test",
    )
    at = (END - INTERVAL).isoformat()
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'v',?,'{}',?)", (spec.model_dump_json(), at))
        lab.open_account(db, 1, spec, started=at)
        pending = [{"code": A.code, "side": "BUY", "budget": 2500, "available": at}]
        db.execute("UPDATE paper_account SET book=json_set(book,'$.pending',json(?))", (json.dumps(pending),))


@pytest.mark.parametrize(("quality", "age", "rejected"), [
    (FRESH, 2, "OUTSIDE_WINDOW"), (FRESH, 3, None), (BACKUP, 300, None), (FRESH, 301, "OUTSIDE_WINDOW"),
    (STALE, 4, "STALE_FALLBACK"), (QualityStatus.UNAVAILABLE, 4, "UNAVAILABLE"),
    (QualityStatus.PARTIAL_FRESH, 4, "UNVERIFIED_SOURCE"),
])
def test_require_online_receipt_and_check_the_close_boundary_in_exchange_time(quality, age, rejected):
    prices = [bar(), bar(end=END + INTERVAL)]
    envelope = response(A, END + timedelta(seconds=age), quality, prices)
    live = decision_inputs.QuoteWindow(prices, envelope, expected=END)
    assert live.blocked == rejected
    assert live.observed == END
    assert live == ([] if rejected else prices[:1])
    assert decision_inputs.QuoteWindow(prices, envelope) == prices


@pytest.mark.parametrize(("prices", "reason"), [
    ([bar(end=END - INTERVAL), bar(end=END + INTERVAL)], "LATE_BAR"),
    ([bar(B), bar(end=END + INTERVAL)], "NO_CLOSED_BAR"),
    ([bar(), bar(price=10.1)], "DUPLICATE_BAR"),
    ([bar().model_copy(update={"frequency_minutes": 1})], "NO_CLOSED_BAR"),
])
async def test_only_the_exact_valid_symbol_and_end_may_advance_the_book(tmp_path, prices, reason):
    fetch = AsyncMock(return_value=response(A, END + timedelta(seconds=3), FRESH, prices))
    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    quote = await lab.bars(A.code, expected=END)
    assert quote.blocked == reason and not quote
    assert fetch.await_args.kwargs["required_close"] == END
    await lab.bars(A.code)
    assert "required_close" not in fetch.await_args.kwargs


async def test_cached_forming_bar_cannot_trade_then_online_retry_fills_once(tmp_path, monkeypatch):
    now = END + timedelta(seconds=3)
    quality = STALE

    async def fetch(capability, symbol, **options):
        assert options["required_close"] == END
        return response(symbol, now, quality, [bar(price=9.2 if quality == STALE else 10.2)])

    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
        assert not db.execute("SELECT 1 FROM paper_decision_input").fetchone()
        assert db.execute("SELECT json_array_length(book,'$.pending') FROM paper_account").fetchone()[0] == 1
        assert tuple(db.execute("SELECT outcome,last_bar FROM paper_minute_poll_gap").fetchone()) == (
            "STALE_FALLBACK", END.isoformat()
        )
        assert db.execute("SELECT current_quotes FROM paper_minute_poll_stage WHERE phase='EVALUATING'").fetchone()[0] == 0
    quality = BACKUP
    for _ in range(2):
        now += timedelta(seconds=25)
        await lab.tick()
    with lab.db() as db:
        payload, = db.execute("SELECT payload FROM paper_decision_input").fetchall()
        data = json.loads(decompress(payload[0]))
        assert data["sources"][A.code]["quality_status"] == "FRESH_FALLBACK"
        assert data["windows"][A.code][-1][4] == 10.2
        assert db.execute("SELECT json_extract(book,'$.fills') FROM paper_account").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 1


async def test_partial_restore_waits_for_retry_then_keeps_only_verified_prices(tmp_path, monkeypatch):
    now = END + timedelta(seconds=132)

    async def fetch(capability, symbol, **kwargs):
        return response(symbol, now, FRESH if symbol == A else STALE, [bar(symbol)])

    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A, B])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        assert db.execute("SELECT outcome FROM paper_minute_account_attempt").fetchone()[0] == "WAITING_FOR_QUOTES"
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
    now = END + INTERVAL - timedelta(seconds=2 * minute_poll.POLL_INTERVAL_SECONDS)
    await lab.tick()
    with lab.db() as db:
        data = json.loads(decompress(db.execute("SELECT payload FROM paper_decision_input").fetchone()[0]))
        assert set(data["windows"]) == {A.code}
        assert data["sources"][B.code]["rejected"] == "STALE_FALLBACK"
        assert json.loads(db.execute("SELECT point FROM paper_point").fetchone()[0])["stale"] == [B.code]


@pytest.mark.parametrize("fault", ["TIMEOUT", "FETCH_ERROR"])
async def test_failed_ticker_retries_without_holding_other_books_or_committing_twice(tmp_path, monkeypatch, fault):
    now = END + timedelta(seconds=132)
    failed = True

    async def fetch(capability, symbol, **kwargs):
        if failed and symbol == B:
            if fault == "TIMEOUT":
                await asyncio.Event().wait()
            raise RuntimeError("private transport details")
        return response(symbol, now, FRESH, [bar(symbol)])

    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A, B])
    with lab.db() as db:
        original = lab.spec(db, 1)
        other = original.model_copy(update={"codes": [A.code]})
        at = (END - INTERVAL).isoformat()
        db.execute("INSERT INTO paper_version VALUES(91,'other',?,'{}',?)", (other.model_dump_json(), at))
        lab.open_account(db, 91, other, started=at)
    monkeypatch.setattr(module, "stamp", lambda: now)
    if fault == "TIMEOUT":
        monkeypatch.setattr(minute_poll, "quote_budget", lambda start, fetching: .1)
    await lab.tick()
    with lab.db() as db:
        results = dict(db.execute("SELECT id,outcome FROM paper_minute_account_attempt"))
        assert results == {1: "WAITING_FOR_QUOTES", 91: "COMMITTED"}
        assert db.execute("SELECT outcome FROM paper_minute_poll_gap WHERE code=?", (B.code,)).fetchone()[0] == fault
        assert db.execute("SELECT json_array_length(book,'$.pending') FROM paper_account WHERE id=1").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM paper_point WHERE id=1").fetchone()
    failed = False
    for _ in range(2):
        now += timedelta(seconds=minute_poll.POLL_INTERVAL_SECONDS)
        await lab.tick()
    with lab.db() as db:
        assert dict(db.execute("SELECT id,count(*) FROM paper_point GROUP BY id")) == {1: 1, 91: 1}
        assert db.execute("SELECT json_extract(book,'$.fills') FROM paper_account WHERE id=1").fetchone()[0] == 1
        data = json.loads(decompress(db.execute("SELECT payload FROM paper_decision_input WHERE id=1").fetchone()[0]))
        assert set(data["windows"]) == {A.code, B.code}
        assert data["seen"] == (END + timedelta(seconds=132 + minute_poll.POLL_INTERVAL_SECONDS)).isoformat()


async def test_last_two_intervals_preserve_fetch_error_evidence_without_the_exception_or_price(tmp_path, monkeypatch):
    now = END + decision_inputs.RECOVERY_WAIT - timedelta(microseconds=1)

    async def fetch(capability, symbol, **kwargs):
        if symbol == B:
            raise RuntimeError("private transport details")
        return response(symbol, now, FRESH, [bar(symbol)])

    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A, B])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
    now += timedelta(microseconds=1)
    await lab.tick()
    with lab.db() as db:
        raw = decompress(db.execute("SELECT payload FROM paper_decision_input").fetchone()[0])
        assert b"private transport details" not in raw
        data = json.loads(raw)
        assert set(data["windows"]) == {A.code}
        source = data["sources"][B.code]
        assert source["quality_status"] == "UNAVAILABLE" and source["failure"] == "FETCH_ERROR"
        assert "retrieved_at" not in source
        assert dict(db.execute("SELECT json_extract(payload, '$.outcomes.FETCH_ERROR'),count(*) "
                               "FROM paper_minute_source_poll GROUP BY 1")) == {1: 2}


async def test_no_request_during_opening_close_delay(tmp_path, monkeypatch):
    fetch = AsyncMock()
    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: END.replace(hour=9, minute=35, second=2))
    await lab.tick()
    fetch.assert_not_awaited()


@pytest.mark.parametrize("stage,delay", [("decide", 917), ("write", 917), ("write", 300.001), ("write", 300)])
async def test_deadline_covers_strategy_and_atomic_book_write(tmp_path, monkeypatch, stage, delay):
    now = END + timedelta(seconds=15)

    async def fetch(capability, symbol, **options):
        return response(symbol, now, FRESH, [bar(symbol, options["required_close"])])

    def resume():
        nonlocal now
        now = END + timedelta(seconds=delay)

    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A])
    with lab.db() as db:
        original = db.execute("SELECT book FROM paper_account").fetchone()[0]
    monkeypatch.setattr(module, "stamp", lambda: now)
    with monkeypatch.context() as interrupted:
        if stage == "decide":
            advance = module.advance

            def slow_strategy(*args, **kwargs):
                resume()
                return advance(*args, **kwargs)

            interrupted.setattr(module, "advance", slow_strategy)
        else:
            connect = lab.db

            @contextmanager
            def delayed_write():
                with connect() as db:
                    db.create_function("resume_clock", 0, resume)
                    db.execute("""CREATE TEMP TRIGGER delayed_input AFTER INSERT ON paper_decision_input
                                  BEGIN SELECT resume_clock(); END""")
                    yield db

            interrupted.setattr(lab, "db", delayed_write)
        await lab.tick()
    with lab.db() as db:
        result = db.execute("SELECT outcome,observed,finished FROM paper_minute_account_attempt").fetchone()
        if delay == 300:
            assert tuple(result) == ("COMMITTED", END.isoformat(), now.isoformat())
            assert db.execute("SELECT json_extract(book,'$.fills') FROM paper_account").fetchone()[0] == 1
            return
        assert tuple(result) == ("WINDOW_EXPIRED", END.isoformat(), now.isoformat())
        assert tuple(db.execute("SELECT book,revision FROM paper_account").fetchone()) == (original, 0)
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
        assert not db.execute("SELECT 1 FROM paper_decision_input").fetchone()
        audit = minute_review.review(db, str(END.date()), as_of=now, sources_only=True)
        slot = next(row for row in audit["slots"] if row["at"] == "14:05")
        assert slot["checks"][0]["gap"] == "WINDOW_EXPIRED"
    # Returning to a current bar must never fill the order using the abandoned decision.
    now = END + 3 * INTERVAL + timedelta(seconds=30)
    await lab.tick()
    with lab.db() as db:
        assert tuple(db.execute("SELECT revision,json_extract(book,'$.fills') FROM paper_account").fetchone()) == (1, 0)
        point, = db.execute("SELECT point FROM paper_point")
        assert json.loads(point[0])["missedBars"] == 3
        assert json.loads(point[0])["events"][0]["action"] == "未成交"
        assert db.execute("SELECT at FROM paper_decision_input").fetchone()[0] == (END + 3 * INTERVAL).isoformat()


async def test_whole_stalled_feed_never_relabels_the_previous_close_for_accounts_or_portfolios(tmp_path, monkeypatch):
    now = END

    async def fetch(capability, symbol, **kwargs):
        return response(symbol, now, STALE, [bar(symbol)])

    lab = PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    rows = [(1, 0, None, {}, {"book": {"positions": {A.code: {}}}, "orders": []})]
    monkeypatch.setattr(module.managed_portfolio, "running", lambda _: rows)
    monkeypatch.setattr(module.portfolio_signals, "subscriptions", AsyncMock(return_value=({}, set())))
    update = AsyncMock()
    monkeypatch.setattr(module.managed_portfolio, "update_accounts", update)
    for offset in range(1, 4):
        for delay in range(3, 300, 25):
            now = END + offset * INTERVAL + timedelta(seconds=delay)
            await lab.tick()
    assert update.await_count == 36
    assert all(not call.args[2][A.code] for call in update.await_args_list)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_poll_gap WHERE outcome='STALE_FALLBACK'").fetchone()[0] == 36
        assert db.execute("SELECT sum(current_quotes) FROM paper_minute_poll_stage").fetchone()[0] == 0
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
        assert db.execute("SELECT json_array_length(book,'$.pending') FROM paper_account").fetchone()[0] == 1
