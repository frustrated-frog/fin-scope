import asyncio
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from finscope_market_data.paper.lab import PaperLab


async def test_late_daily_inputs_pause_before_authoring_and_retry_only_when_due(tmp_path, monkeypatch):
    from finscope_market_data.paper import daily_python, research
    from finscope_market_data.paper.cross_history_window import PendingWindow

    class Clock:
        @staticmethod
        def now(zone):
            return now

    def unavailable(*args):
        raise PendingWindow("盘后包未到")

    now = datetime.fromisoformat("2026-12-31T20:00:00+08:00")
    jobs = PaperLab(tmp_path / "paper.db", None).jobs
    monkeypatch.setattr(research, "datetime", Clock)
    monkeypatch.setattr(daily_python, "prepare", unavailable)
    job = daily_python.queue(jobs, now)["jobId"]
    for attempt in range(4):
        row = jobs.poll_queue(False)
        assert row["id"] == job
        await jobs.process(job, json.loads(row["request"]))
        now += timedelta(minutes=14)
        assert not jobs.poll_queue(True)
        now += timedelta(minutes=1)
    request = json.loads(jobs.poll_queue(False)["request"])
    assert "programs" not in request and request["windowRetries"] == 4
    with pytest.raises(PendingWindow):
        await jobs.process(job, request)


def busy(code):
    error = sqlite3.OperationalError("busy")
    error.sqlite_errorcode = code
    return error


@pytest.mark.parametrize("operation", ["poll", "save"])
async def test_busy_queue_keeps_its_lease_and_never_replays_a_failed_job(tmp_path, monkeypatch, operation):
    lab = PaperLab(tmp_path / "paper.db", None)
    jobs = lab.jobs
    ids = [jobs.submit({"n": n})["jobId"] for n in range(2)]
    stop = asyncio.Event()
    waits, calls, recovery = [], [], []
    poll, save = jobs.poll_queue, jobs.record_failure

    async def backoff():
        waits.append("retry")
        raise TimeoutError

    def polling(recover):
        recovery.append(recover)
        if operation == "poll" and len(recovery) == 1:
            raise busy(sqlite3.SQLITE_BUSY_SNAPSHOT)
        return poll(recover)

    def saving(job, message):
        if operation == "save" and not waits:
            raise busy(sqlite3.SQLITE_LOCKED)
        save(job, message)

    async def process(job, request):
        calls.append(job)
        if request["n"] == 0:
            raise ValueError("invalid program")
        jobs.update(job, "DONE", "ok")
        stop.set()

    monkeypatch.setattr(jobs, "process", process)
    monkeypatch.setattr(jobs, "poll_queue", polling)
    monkeypatch.setattr(jobs, "record_failure", saving)
    monkeypatch.setattr(stop, "wait", backoff)
    await asyncio.wait_for(jobs.run(stop), 5)
    assert calls == ids and waits == ["retry"]
    assert recovery == ([True, True, False] if operation == "poll" else [True, False])
    with lab.db() as db:
        rows = db.execute("SELECT state,log FROM paper_job ORDER BY id").fetchall()
        assert [(r[0], json.loads(r[1])) for r in rows] == [("FAILED", ["invalid program"]), ("DONE", ["ok"])]


async def test_stop_still_persists_failure_without_overwriting_terminal_status(tmp_path, monkeypatch):
    jobs = PaperLab(tmp_path / "paper.db", None).jobs
    job = jobs.submit({})["jobId"]
    stop = asyncio.Event()

    async def process(*_):
        stop.set()
        raise ValueError("bad input")

    monkeypatch.setattr(jobs, "process", process)
    await jobs.run(stop)
    jobs.record_failure(job, "duplicate")
    with jobs.lab.db() as db:
        status, log = db.execute("SELECT state,log FROM paper_job").fetchone()
        assert status == "FAILED" and json.loads(log) == ["bad input"]


async def test_queue_does_not_hide_non_retryable_database_errors(tmp_path, monkeypatch):
    jobs = PaperLab(tmp_path / "paper.db", None).jobs

    def broken(*args):
        raise sqlite3.OperationalError("missing table")

    monkeypatch.setattr(jobs, "poll_queue", broken)
    with pytest.raises(sqlite3.OperationalError, match="missing table"):
        await jobs.run(asyncio.Event())
