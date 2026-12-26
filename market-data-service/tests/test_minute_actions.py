"""A blocked quote is evidence of receipt, never a fill or a ledger mark."""

import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from finscope_market_data.models import MinutePriceBar, QualityStatus, StockSymbol
from finscope_market_data.paper import decision_inputs, minute_poll, minute_sources
from finscope_market_data.paper.engine import SHANGHAI, advance, new_book
from finscope_market_data.paper.lab import PaperLab, Research
from finscope_market_data.paper.minute_poll import AccountOutcome as Outcome
from finscope_market_data.paper.research import PythonRule

CLOSE = datetime(2026, 12, 18, 15, tzinfo=SHANGHAI)
NOW = CLOSE + timedelta(seconds=4)
START = (CLOSE - timedelta(days=1)).isoformat()
CODE = "600000"
OTHER = "600001"


def quote(code=CODE, price=10):
    return MinutePriceBar(
        symbol=StockSymbol(code=code, market="SH"),
        observed_at=CLOSE,
        frequency_minutes=5,
        open=10,
        high=11,
        low=9,
        close=price,
        volume=500,
    )


def account(lab, codes=(CODE,), sdk=1):
    rule = PythonRule(
        kind="python",
        name="test",
        hypothesis="test",
        factor="test",
        code="pass",
        image="sha256:" + "a" * 64,
        snapshot="b" * 64,
        exDateAccounting=True,
        sdkVersion=sdk,
    )
    spec = Research(
        rule=rule, pool="WATCHLIST", source="snapshot", capital=10000, codes=list(codes), origin="test"
    )
    book = dict(
        new_book(10000),
        last=START,
        anchors=dict.fromkeys(codes, 9),
        pending=[{"code": CODE, "side": "BUY", "budget": 2000, "available": START}],
    )
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'base',?,'{}',?)", (spec.model_dump_json(), START))
        db.execute(
            "INSERT INTO paper_account(id,started,book,status) VALUES(1,?,?,'开始')", (START, json.dumps(book))
        )
        return db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v ON a.id=v.id").fetchone()


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr("finscope_market_data.paper.lab.stamp", lambda: NOW)
    instance = PaperLab(tmp_path / "paper.db", lambda: None)

    async def forward(book, rule, spec, history, end, seen, decision_clock):
        return advance(
            book, None, history, end, seen, spec.capital, decide=lambda *_: ({}, {}), universe=spec.codes
        )

    monkeypatch.setattr(instance, "forward", AsyncMock(side_effect=forward))
    monkeypatch.setattr(instance, "action_events", AsyncMock(return_value=None))
    return instance


async def test_python_input_records_only_used_closes_after_action_filtering(lab, monkeypatch):
    from test_minute_freshness import response

    account(lab, (CODE, OTHER))
    lab.action_events.side_effect = lambda code, *_: [] if code == OTHER else None

    async def bars(code, *, expected):
        prices = [quote(code).model_copy(update={"observed_at": CLOSE - timedelta(minutes=i)})
                  for i in (10, 5, 0)]
        source = response(prices[-1].symbol, NOW, QualityStatus.FRESH_FALLBACK, prices)
        return decision_inputs.QuoteWindow(prices, source, expected=expected)

    monkeypatch.setattr(lab, "bars", bars)
    await lab.tick()
    with lab.db() as db:
        at, payload = db.execute("SELECT at,payload FROM paper_minute_close_input").fetchone()
        receipt = minute_sources.decode_snapshot(payload)
        assert at == CLOSE.isoformat()
        assert receipt["seen"] == receipt["ready"] == NOW.isoformat()
        assert receipt["universe"] == [CODE, OTHER]
        assert set(receipt["windows"]) == {OTHER}
        assert [b[0] for b in receipt["windows"][OTHER]] == [
            (CLOSE - timedelta(minutes=5)).isoformat(), CLOSE.isoformat()]
        assert minute_sources.decision(receipt)["standby"] == 1
        assert db.execute("SELECT count(*) FROM paper_decision_input").fetchone()[0] == 0
        assert db.execute("SELECT outcome FROM paper_minute_account_attempt").fetchone()[0] == Outcome.COMMITTED


async def test_personal_lab_does_not_create_or_write_ordinary_proof(lab):
    lab.source_path = lab.path.parent / "other.db"
    row = account(lab)
    lab.action_events.return_value = []
    assert await lab._minute_account(row, {CODE: [quote()]}, NOW, {}, lab.python_slots, NOW)
    with lab.db() as db:
        assert db.execute("SELECT outcome FROM paper_minute_account_attempt").fetchone()[0] == Outcome.COMMITTED
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='paper_minute_close_input'").fetchone()


@pytest.mark.parametrize("failure", ["action", "encoding", "writing", "expired", "conflict"])
async def test_missing_close_proof_does_not_change_attempt_or_book(lab, monkeypatch, failure):
    row = account(lab)
    if failure != "action":
        lab.action_events.return_value = []
    if failure == "encoding":
        def broken(**kwargs):
            raise ValueError("cannot encode")

        monkeypatch.setattr(decision_inputs, "encode_close", broken)
    if failure == "writing":
        with lab.db() as db:
            db.execute("""CREATE TRIGGER no_receipts BEFORE INSERT ON paper_minute_close_input
                       BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END""")
    if failure == "conflict":
        with lab.db() as db:
            db.execute("UPDATE paper_account SET lifecycle='PAUSED'")
    if failure == "expired":
        forward = lab.forward

        async def delayed(*args, **kwargs):
            result = await forward(*args, **kwargs)
            monkeypatch.setattr("finscope_market_data.paper.lab.stamp", lambda: NOW + timedelta(minutes=5))
            return result

        monkeypatch.setattr(lab, "forward", delayed)
    assert await lab._minute_account(row, {CODE: [quote()]}, NOW, {}, lab.python_slots, NOW)
    outcome = {"conflict": Outcome.REVISION_CONFLICT, "expired": Outcome.WINDOW_EXPIRED,
               "action": Outcome.WAITING_FOR_ACTIONS}.get(failure, Outcome.COMMITTED)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_close_input").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == int(outcome == Outcome.COMMITTED)
        assert db.execute("SELECT outcome FROM paper_minute_account_attempt").fetchone()[0] == outcome


@pytest.mark.asyncio
async def test_retry_records_one_raw_receipt_without_changing_book_and_survives_close(lab, monkeypatch):
    row = account(lab)
    for i in range(2):
        assert await lab.update_account(row, {CODE: [quote(price=10 + i)]}, NOW) == (
            Outcome.WAITING_FOR_ACTIONS,
            CLOSE,
        )
    lab.forward.assert_not_awaited()
    late = NOW + timedelta(minutes=6)
    monkeypatch.setattr("finscope_market_data.paper.lab.stamp", lambda: late)
    assert await lab.update_account(row, {CODE: [quote()]}, late) == (Outcome.NO_FRESH_BAR, CLOSE)
    with lab.db() as db:
        assert tuple(db.execute("SELECT book,revision,status FROM paper_account").fetchone()) == (
            row["book"],
            0,
            minute_poll.ACTION_MISSED,
        )
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM paper_minute_action_gap").fetchone()[0] == 1
        for at in (NOW, NOW + timedelta(seconds=25)):
            minute_poll.account_attempt(db, at, 1, (Outcome.WAITING_FOR_ACTIONS, CLOSE), at)
        health = lab.execution_health(db, 1, row, late)
        assert health["missed"] == 48 and health["actionWaitTimes"] == ["15:00"]
        assert health["lastActionGap"] == {
            "at": CLOSE.isoformat(),
            "captured": NOW.isoformat(),
            "prices": {CODE: 10},
        }
        assert not lab.execution_health(db, 1, row, NOW)["actionWaitTimes"]


def test_restart_uses_observed_close_attempt_without_inventing_old_quotes(lab):
    row = account(lab)
    weekend = NOW + timedelta(days=1)
    with lab.db() as db:
        db.execute("UPDATE paper_account SET status=?", (minute_poll.WAITING_QUOTES,))
        minute_poll.account_attempt(db, NOW, 1, (Outcome.NO_FRESH_BAR, CLOSE), NOW)
        minute_poll.reconcile_closed(db, weekend)
        assert db.execute("SELECT status FROM paper_account").fetchone()[0] == minute_poll.WAITING_QUOTES
        later = NOW + timedelta(seconds=25)
        minute_poll.account_attempt(db, later, 1, (Outcome.WAITING_FOR_ACTIONS, CLOSE), later)
        minute_poll.reconcile_closed(db, weekend)
        assert db.execute("SELECT status FROM paper_account").fetchone()[0] == minute_poll.ACTION_MISSED
        health = lab.execution_health(db, 1, row, weekend)
        assert health["actionWaitTimes"] == ["15:00"] and "lastActionGap" not in health


@pytest.mark.asyncio
async def test_same_bar_recovery_commits_once_and_excludes_resolved_gap(lab):
    row = account(lab)
    data = {CODE: [quote()]}
    assert (await lab.update_account(row, data, NOW))[0] == Outcome.WAITING_FOR_ACTIONS
    lab.action_events.return_value = []
    assert (await lab.update_account(row, data, NOW))[0] == Outcome.COMMITTED
    assert (await lab.update_account(row, data, NOW))[0] == Outcome.REVISION_CONFLICT
    with lab.db() as db:
        minute_poll.reconcile_closed(db, NOW + timedelta(days=1))
        assert db.execute("SELECT status FROM paper_account").fetchone()[0] == minute_poll.CLOSED
        health = lab.execution_health(db, 1, row, NOW + timedelta(minutes=6))
        assert health["executed"] == 1 and health["actionWaitTimes"] == []
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["timeout", "invalid", "unknown"])
async def test_unavailable_symbol_isolated_and_unfilled_reason_correct(lab, monkeypatch, mode):
    row = account(lab, (CODE, OTHER))

    async def actions(code, *args):
        if code == OTHER:
            return []
        if mode == "timeout":
            await asyncio.Event().wait()
        if mode == "invalid":
            raise ValueError("malformed actions")
        return [{"ex_date": "2026-12-18", "termsKnown": False}]

    monkeypatch.setattr(minute_poll, "ACTION_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(lab, "action_events", actions)
    assert (await lab.update_account(row, {c: [quote(c)] for c in [CODE, OTHER]}, NOW))[0] == Outcome.COMMITTED
    with lab.db() as db:
        tick = json.loads(db.execute("SELECT point FROM paper_point").fetchone()[0])
        book = json.loads(db.execute("SELECT book FROM paper_account").fetchone()[0])
        assert tick["unverifiedActions"] == tick["stale"] == [CODE]
        assert tick["events"][0]["reason"] == "已收到行情，公司行为待核验"
        assert book["lastObserved"] == {OTHER: CLOSE.isoformat()} and book["fills"] == 0
        assert db.execute("SELECT count(*) FROM paper_minute_action_gap").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_feature_error_is_distinct_from_action_wait(lab, monkeypatch):
    row = account(lab, sdk=2)
    lab.action_events.return_value = []
    monkeypatch.setattr(lab.features, "attach", AsyncMock(side_effect=ValueError("invalid feature")))
    assert (await lab.update_account(row, {CODE: [quote()]}, NOW))[0] == Outcome.STRATEGY_ERROR
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_action_gap").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_stale_revision_and_paused_accounts_do_not_write_receipts(lab):
    row = account(lab)
    for change in ("revision=1", "revision=0,lifecycle='PAUSED'"):
        with lab.db() as db:
            db.execute("UPDATE paper_account SET " + change)
        assert (await lab.update_account(row, {CODE: [quote()]}, NOW))[0] == Outcome.REVISION_CONFLICT
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_action_gap").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_slow_check_cannot_use_an_expired_quote(lab, monkeypatch):
    row = account(lab)

    async def actions(*args):
        monkeypatch.setattr("finscope_market_data.paper.lab.stamp", lambda: NOW + timedelta(minutes=5))
        return []

    monkeypatch.setattr(lab, "action_events", actions)
    assert (await lab.update_account(row, {CODE: [quote()]}, NOW))[0] == Outcome.NO_FRESH_BAR
    lab.forward.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelling_one_subscriber_does_not_cancel_another(lab):
    release = asyncio.Event()

    async def fetch(*args):
        await release.wait()
        return []

    lab.action_events.side_effect = fetch

    def submit():
        return asyncio.create_task(lab.forward_actions({CODE: [quote()]}, {"anchors": {CODE: 9}}, START, CLOSE))

    first, second = submit(), submit()
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert CODE in await second
    lab.action_events.assert_awaited_once()
