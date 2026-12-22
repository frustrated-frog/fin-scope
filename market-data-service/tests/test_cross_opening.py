import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from finscope_market_data.models import MinutePriceBar, StockSymbol
from finscope_market_data.paper import (
    cross_job,
    cross_live,
    cross_opening,
    minute_poll,
    personal_jobs,
    research_rights,
)
from finscope_market_data.paper import cross_opening_log as journal
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.lab import PaperLab

OPEN = datetime.fromisoformat("2026-12-15T09:35:03+08:00")
END = OPEN.replace(second=0)
CLOSE = END.replace(minute=40)
FROZEN = OPEN.replace(day=14, hour=20)
A, B = "600001", "000002"


def first_bar(code):
    return MinutePriceBar(
        symbol=StockSymbol(market="SH" if code.startswith("6") else "SZ", code=code),
        observed_at=END,
        frequency_minutes=5,
        open=10.0,
        high=11.0,
        low=9.0,
        close=10.0,
        volume=100000,
    )


class Feed:
    def __init__(self):
        self.calls = []
        self.bars = {}
        self.gates = {}

    async def collect(self, codes, stamp, clock):
        [code] = codes
        self.calls.append(code)
        if code in self.gates:
            await self.gates[code].wait()
        bar = self.bars.get(code, first_bar(code))
        if isinstance(bar, Exception):
            raise bar
        trace = [
            {
                "requestedAt": stamp.isoformat(),
                "receivedAt": clock().isoformat(),
                "host": "test",
                "result": "取得合格行情" if bar else "首根五分钟线尚未返回",
            }
        ]
        return ({code: bar} if bar else {}), {code: trace}


@pytest.fixture
def clock(monkeypatch):
    current = SimpleNamespace(stamp=OPEN)
    monkeypatch.setattr(cross_live, "now", lambda: current.stamp)
    return current


@pytest.fixture
def lab(tmp_path):
    lab = PaperLab(tmp_path / "lab.db", None)
    lab.opening_feed = Feed()
    return lab


def enroll(lab, account, *codes, published=FROZEN, cadence="DAILY"):
    book = new_book(10000)
    cross_live.freeze_weights(book, {c: 0.4 for c in codes}, str(FROZEN.date()), OPEN.date(), published)
    spec = {"capital": 10000, "rule": {"crossCadence": cadence}}
    with lab.db() as db:
        db.execute(
            "INSERT INTO paper_version VALUES(?,?,?,'{}',?)",
            (account, str(account), json.dumps(spec), FROZEN.isoformat()),
        )
        db.execute(
            "INSERT INTO paper_account(id,started,book,status) VALUES(?,?,?,'RUNNING')",
            (account, FROZEN.isoformat(), json.dumps(book)),
        )


def audit(lab, account=1, stamp=CLOSE):
    with lab.db() as db:
        return journal.latest(db, account, stamp)


def points(lab):
    with lab.db() as db:
        return {k: json.loads(v) for k, v in db.execute("SELECT id,point FROM paper_point")}


async def run(lab, clock):
    await cross_opening.execute(lab, cross_live.accounts(lab), clock.stamp)


async def test_freeze_without_wake_is_distinct_from_a_failed_quote_and_private_book(lab, clock):
    enroll(lab, 1, A)
    enroll(lab, 2, B, published=END.replace(minute=30))
    cross_opening.prepare(lab, OPEN.date())
    assert not audit(lab, stamp=FROZEN) and not audit(lab, 2)
    for minute, second in ((29, 0), (35, 2), (40, 0)):
        clock.stamp = OPEN.replace(minute=minute, second=second)
        await run(lab, clock)
    row = audit(lab)
    assert row["phase"] == "PLANNED" and row["rounds"] == 0 and row["expired"]
    assert row["first"] is None and row["missing"] == [{"code": A, "reason": "没有取价回执"}]
    assert not lab.opening_feed.calls and not points(lab)
    private = personal_jobs.isolated(lab)
    await cross_opening.execute(private, cross_live.accounts(lab), OPEN)
    with private.db() as db:
        assert journal.latest(db, 1, CLOSE) is None
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'paper_cross_open%'").fetchone()


async def test_slow_quote_and_slow_rights_do_not_block_ready_books_or_duplicate_orders(lab, clock, monkeypatch):
    enroll(lab, 1, A)
    enroll(lab, 2, B, cadence="WEEKLY")
    enroll(lab, 3, A)
    enroll(lab, 4)
    slow_quote = lab.opening_feed.gates[B] = asyncio.Event()
    slow_rights, ready = asyncio.Event(), asyncio.Event()
    refresh = research_rights.refresh

    async def delayed(paper, book, *args, **kwargs):
        if B in book["crossTargets"]:
            await slow_rights.wait()
        await refresh(paper, book, *args, **kwargs)

    monkeypatch.setattr(research_rights, "refresh", delayed)
    save = cross_live.save_observation

    def signal(db, row, *args):
        result = save(db, row, *args)
        if row["id"] == 3:
            ready.set()
        return result

    monkeypatch.setattr(cross_live, "save_observation", signal)
    rows = cross_live.accounts(lab)
    task = asyncio.create_task(cross_opening.execute(lab, rows, OPEN))
    await asyncio.wait_for(ready.wait(), 1)
    assert points(lab).keys() == {1, 3, 4}
    assert not task.done() and audit(lab, 2, OPEN)["phase"] == "FETCHING"
    slow_quote.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not task.done() and audit(lab, 2, OPEN)["ready"] == 1
    slow_rights.set()
    await task
    assert points(lab).keys() == {1, 2, 3, 4}
    assert points(lab)[1]["holdings"] == {A: 400} and points(lab)[4]["events"] == []
    assert points(lab)[2]["events"][0]["openingQuotes"][0]["host"] == "test"
    await cross_opening.execute(lab, rows, OPEN)
    await run(lab, clock)
    assert sorted(lab.opening_feed.calls) == [B, A]
    assert all(row["revision"] == 1 for row in cross_live.accounts(lab))
    assert audit(lab)["phase"] == "MATCHED" and audit(lab)["rounds"] == 1 and not audit(lab)["expired"]


async def test_restart_reuses_verified_receipt_only_in_same_window(lab, clock):
    enroll(lab, 1, A, B)
    lab.opening_feed.bars[B] = None
    await run(lab, clock)
    assert not points(lab)
    before = audit(lab, stamp=OPEN)
    assert before["phase"] == "WAITING" and before["ready"] == 1 and before["required"] == 2
    assert before["missing"] == [{"code": B, "reason": "首根五分钟线尚未返回"}]
    resumed = PaperLab(lab.path, None)
    resumed.opening_feed = Feed()
    clock.stamp = OPEN + timedelta(seconds=20)
    await run(resumed, clock)
    assert resumed.opening_feed.calls == [B]
    result = audit(resumed)
    assert result["rounds"] == 2 and result["missing"] == []
    assert result["first"] == OPEN.isoformat() and result["finished"] == clock.stamp.isoformat()
    traces = {e["code"]: e["openingQuotes"] for e in points(resumed)[1]["events"]}
    assert len(traces[A]) == 1 and len(traces[B]) == 2
    with resumed.db() as db:
        assert not journal.restore(db, {A}, END, CLOSE)
        assert not journal.restore(db, {B}, END, OPEN)
        assert not journal.restore(db, {A}, END.replace(day=16), OPEN.replace(day=16))
        journal.record(db, A, END, CLOSE, None, traces[B])
        assert journal.restore(db, {A}, END, clock.stamp)[A][0] == first_bar(A)


@pytest.mark.parametrize(
    "bar",
    [
        first_bar(A),
        first_bar(B).model_copy(update={"volume": 0}),
        first_bar(B).model_copy(update={"observed_at": END.replace(day=14)}),
        first_bar(B).model_copy(update={"frequency_minutes": 1}),
        first_bar(B).model_copy(update={"high": 5}),
        TimeoutError(),
        ValueError("bad response"),
    ],
)
async def test_partial_cutover_keeps_provenance_without_fabricating_missing_fill(lab, clock, bar):
    enroll(lab, 1, A, B)
    lab.opening_feed.bars[B] = bar
    clock.stamp = OPEN.replace(minute=39, second=29)
    await run(lab, clock)
    assert not points(lab) and audit(lab, stamp=clock.stamp)["ready"] == 1
    clock.stamp += timedelta(seconds=1)
    await run(lab, clock)
    point = points(lab)[1]
    assert point["holdings"] == {A: 400}
    [failure] = [e for e in point["events"] if e["code"] == B]
    assert failure["fillStatus"] == "UNFILLED" and failure["openingQuotes"][-1]["result"] != "取得合格行情"
    assert audit(lab)["phase"] == "MATCHED" and audit(lab)["ready"] == 1
    assert audit(lab)["missing"][0]["reason"] == failure["openingQuotes"][-1]["result"]
    enroll(lab, 2, B)
    lab.opening_feed.bars.clear()
    clock.stamp += timedelta(seconds=1)
    await run(lab, clock)
    assert audit(lab, 2)["ready"] == 1 and audit(lab)["ready"] == 1


@pytest.mark.parametrize("stage", ["feed", "rights", "write", "transaction"])
async def test_wall_clock_crossing_deadline_never_backfills(lab, clock, monkeypatch, stage):
    enroll(lab, 1, A)
    feed = lab.opening_feed.collect
    matcher = cross_live.match_weight_open

    async def collect(*args):
        result = await feed(*args)
        if stage == "feed":
            clock.stamp = CLOSE
        return result

    async def rights(*args, **kwargs):
        if stage == "rights":
            clock.stamp = CLOSE

    def slow_match(*args):
        point = matcher(*args)
        if stage == "write":
            clock.stamp = CLOSE
        return point

    save = cross_live.save_observation

    def slow_save(*args):
        result = save(*args)
        if stage == "transaction":
            clock.stamp = CLOSE
        return result

    monkeypatch.setattr(cross_live, "save_observation", slow_save)
    monkeypatch.setattr(lab.opening_feed, "collect", collect)
    monkeypatch.setattr(research_rights, "refresh", rights)
    monkeypatch.setattr(cross_live, "match_weight_open", slow_match)
    await run(lab, clock)
    await run(lab, clock)
    assert audit(lab)["expired"] and audit(lab)["ready"] == int(stage != "feed")
    assert not points(lab) and cross_live.accounts(lab)[0]["revision"] == 0
    expected = {"feed": "WAITING", "rights": "VERIFYING"}.get(stage, "LATE_WRITE")
    assert audit(lab)["phase"] == expected


async def test_desk_audit_is_independent_of_close_sample_and_shows_each_leg(lab, clock, monkeypatch):
    enroll(lab, 1, A)
    enroll(lab, 2, B)
    job = cross_job.enqueue(lab.jobs, "2026-12-11")["jobId"]
    versions = [{"id": i, "control": i == 2, "capital": 10000} for i in (1, 2)]
    study = {
        "portfolioAware": True,
        "family": "QUALITY",
        "versions": versions,
        "selection": {"names": {}, "mode": "MARKET_DAILY", "rule": {}, "sessions": {}},
    }
    with lab.db() as db:
        cross_job.save(db, job, {"studies": {"QUALITY": study}})
    monkeypatch.setattr(cross_job, "datetime", SimpleNamespace(now=lambda _: CLOSE))
    lab.opening_feed.bars[B] = None
    await run(lab, clock)
    review = cross_job.reports(lab.jobs)[0]["studies"][0]["forwardReview"]
    assert review["days"] == 0
    main, peer = review["opening"]
    assert main["account"] == 1 and main["phase"] == "MATCHED"
    assert peer["account"] == 2 and peer["expired"] and peer["missing"][0]["code"] == B
    assert "lastMissedOpening" not in review
    close_at = END.replace(hour=15, minute=0)
    monkeypatch.setattr(cross_job, "datetime", SimpleNamespace(now=lambda _: close_at))
    book = next(json.loads(r["book"]) for r in cross_live.accounts(lab) if r["id"] == 2)
    with lab.db() as db:
        day = CLOSE.date().isoformat()
        events = cross_live.expire_weight_plan(book, day, OPEN.replace(day=16).date(), close_at)
        point = {"at": close_at.isoformat(), "equity": 10000, "cash": 10000, "holdings": {}, "events": events}
        db.execute("INSERT INTO paper_point VALUES(?,?,?)", (2, point["at"], json.dumps(point)))
    missed = cross_job.reports(lab.jobs)[0]["studies"][0]["forwardReview"]["lastMissedOpening"]
    assert missed == {"day": day, "accounts": [{"account": 2, "codes": [B], "phase": "WAITING", "rounds": 1}]}


def test_last_miss_uses_original_opening_day_and_ignores_unrelated_or_future_events(lab):
    at = CLOSE.replace(hour=15)
    with lab.db() as db:
        db.execute("DROP TABLE paper_cross_opening")  # Pre-journal snapshot of the temporary lab.
        for account, day, codes in ((1, 14, [A]), (2, 14, [B, A]), (3, 15, [B]), (1, 16, [A])):
            events = [
                {"code": c, "available": END.replace(day=day).isoformat(), "reason": "开盘撮合窗口已过"}
                for c in codes
            ]
            events.append({"code": B, "reason": "首根五分钟线尚未返回"})
            db.execute(
                "INSERT INTO paper_point VALUES(?,?,?)",
                (account, at.replace(day=max(day, 15)).isoformat(), json.dumps({"events": events})),
            )
        versions = [{"id": 1}, {"id": 2}]
        assert not journal.last_missed(db, versions, CLOSE)
        result = journal.last_missed(db, versions, at)
        assert result["day"] == "2026-12-14"
        assert result["accounts"] == [
            {"account": 1, "codes": [A], "phase": None, "rounds": None},
            {"account": 2, "codes": [B, A], "phase": None, "rounds": None},
        ]
        assert journal.last_missed(db, versions, at.replace(day=16))["day"] == "2026-12-16"


async def test_stale_revision_and_account_error_are_isolated(lab, clock, monkeypatch):
    enroll(lab, 1, A)
    enroll(lab, 2, B)
    enroll(lab, 3, A)
    rows = cross_live.accounts(lab)
    with lab.db() as db:
        db.execute("UPDATE paper_account SET lifecycle='PAUSED' WHERE id=1")
    record = journal.record

    def broken(db, code, *args):
        if code == B:
            raise ValueError("bad journal")
        return record(db, code, *args)

    monkeypatch.setattr(journal, "record", broken)

    async def rights(paper, book, *args, **kwargs):
        if B in book["crossTargets"]:
            raise ValueError("bad rights")
        raise TimeoutError

    monkeypatch.setattr(research_rights, "refresh", rights)
    await cross_opening.execute(lab, rows, OPEN)
    assert points(lab).keys() == {3}
    assert audit(lab)["phase"] == "CONFLICT" and audit(lab, 2)["phase"] == "ERROR"
    assert audit(lab, 3)["rightsPending"]


async def test_opening_wake_and_retry_schedule_are_bounded(monkeypatch):
    start = END.replace(minute=0)
    assert minute_poll.opening_seconds(start) == 2400
    assert minute_poll.opening_seconds(start.replace(hour=8)) == minute_poll.opening_seconds(CLOSE) == 0
    assert minute_poll.opening_seconds(start.replace(day=19)) == 0
    assert cross_opening.delay(END) == 3 and cross_opening.delay(OPEN) == 4
    assert cross_opening.delay(OPEN.replace(minute=39, second=29)) == 1
    assert cross_opening.delay(OPEN.replace(minute=39, second=30)) == 2
    assert cross_opening.delay(CLOSE) == 30
    stop = asyncio.Event()
    process = Mock(returncode=None, wait=AsyncMock())

    async def start_process(*args):
        stop.set()
        return process

    spawn = AsyncMock(side_effect=start_process)
    monkeypatch.setattr(minute_poll.sys, "platform", "darwin")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    await minute_poll.guard_trading_hours(stop, lambda: start, system_sleep=True)
    assert spawn.await_args.args[:4] == ("/usr/bin/caffeinate", "-s", "-t", "2400")
    process.terminate.assert_called_once()
    process.wait.assert_awaited_once()
