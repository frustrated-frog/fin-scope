import asyncio
import json
import sqlite3

import pytest

from finscope_market_data.paper.lab import PaperLab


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
