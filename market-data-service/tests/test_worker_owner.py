import asyncio
from contextlib import asynccontextmanager, ExitStack
import sys
import time

import pytest
from fastapi.testclient import TestClient

from finscope_market_data.app import create_app
from finscope_market_data.paper import alpha_registry, continuous_comparison
from finscope_market_data.settings import Settings
from finscope_market_data.worker_owner import WorkerOwner, WorkerTasks


@asynccontextmanager
async def passive():
    yield


async def await_role(owner, role):
    async with asyncio.timeout(4):
        while owner.role != role:
            await asyncio.sleep(.005)


@pytest.mark.parametrize("crash", [False, True])
def test_standby_serves_then_takes_over_from_a_separate_process(tmp_path, crash):
    script = """
import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from finscope_market_data.worker_owner import WorkerOwner

@asynccontextmanager
async def existing():
    yield
    print("draining", flush=True)
    sys.stdin.readline()

async def run():
    owner = WorkerOwner(Path(sys.argv[1]))
    async with owner.manage(existing):
        print(owner.role, flush=True)
        if sys.stdin.readline().strip() == "crash":
            os._exit(17)

asyncio.run(run())
"""

    async def run():
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-c", script, str(tmp_path), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        started = []

        @asynccontextmanager
        async def standby():
            started.append("start")
            yield
            started.append("stop")

        owner = WorkerOwner(tmp_path, interval=.01)
        try:
            assert await asyncio.wait_for(proc.stdout.readline(), 8) == b"ACTIVE\n"
            async with owner.manage(standby):
                await asyncio.sleep(.04)
                assert owner.role == "STANDBY" and not started
                proc.stdin.write(b"crash\n" if crash else b"close\n")
                if not crash:
                    assert await asyncio.wait_for(proc.stdout.readline(), 2) == b"draining\n"
                    await asyncio.sleep(.04)
                    assert owner.role == "STANDBY" and not started
                    proc.stdin.write(b"finish\n")
                assert await asyncio.wait_for(proc.wait(), 4) == (17 if crash else 0)
                await await_role(owner, "ACTIVE")
                assert started == ["start"]
        finally:
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), 4)
        assert owner.role == "INACTIVE" and started == ["start", "stop"]

    asyncio.run(run())


def test_multiple_waiters_one_owner_per_directory_and_no_start_after_shutdown(tmp_path):
    async def run():
        a, b, c = [WorkerOwner(tmp_path, interval=.01) for _ in range(3)]
        independent = WorkerOwner(tmp_path / "separate")
        async with a.manage(passive), b.manage(passive), independent.manage(passive):
            assert a.role == independent.role == "ACTIVE"
            async with c.manage(passive):
                await asyncio.sleep(.04)
                assert b.role == c.role == "STANDBY"
            assert c.role == "INACTIVE"
        async with c.manage(passive):
            assert b.role == "INACTIVE" and c.role == "ACTIVE"

    asyncio.run(run())


def test_startup_and_handover_failures_release_lock_without_claiming_success(tmp_path):
    @asynccontextmanager
    async def broken():
        raise ValueError("initialization failed")
        yield

    async def run():
        first, waiting = WorkerOwner(tmp_path), WorkerOwner(tmp_path, interval=.01)
        with pytest.raises(ValueError, match="initialization"):
            async with first.manage(broken):
                pytest.fail("Failed startup yielded")
        assert first.role == "INACTIVE"
        owner = first.manage(passive)
        await owner.__aenter__()
        async with waiting.manage(broken):
            assert waiting.role == "STANDBY"
            await owner.__aexit__(None, None, None)
            await await_role(waiting, "FAILED")
            async with first.manage(passive):
                assert first.role == "ACTIVE"

    asyncio.run(run())


def test_wait_for_remaining_workers_after_one_failure_and_cancel_only_interruptible_tasks():
    async def run():
        completed = []

        async def fail():
            await group.stop.wait()
            raise RuntimeError("failed at exit")

        async def slow():
            await group.stop.wait()
            await asyncio.sleep(.01)
            completed.append("finished")

        async def blocked():
            try:
                await asyncio.Event().wait()
            finally:
                completed.append("cancelled")

        with pytest.raises(RuntimeError, match="failed at exit"):
            async with WorkerTasks() as group:
                group.start(fail())
                group.start(slow())
                group.start(blocked(), cancel=True)
                await asyncio.sleep(0)
        assert completed == ["cancelled", "finished"]

    asyncio.run(run())


@pytest.mark.parametrize("fail", [False, True])
def test_two_http_instances_keep_reads_available_and_only_the_owner_registers_workers(tmp_path, monkeypatch, fail):
    boots, registrations, started = [], [], []

    def bootstrap(directory):
        boots.append(directory)
        if len(boots) == 2 and fail:
            raise ValueError("registration failed")

    def record(self, work, *, cancel=False):
        started.append((work.__qualname__, cancel))
        work.close()

    monkeypatch.setattr(alpha_registry, "bootstrap", bootstrap)
    monkeypatch.setattr(continuous_comparison, "enroll", lambda paper: registrations.append(paper.path))
    monkeypatch.setattr(WorkerTasks, "start", record)
    config = Settings(data_dir=tmp_path, fuyao_api_key=" ")
    first, second = (create_app(settings=config) for _ in range(2))
    with ExitStack() as stack:
        a = stack.enter_context(TestClient(first))
        assert a.get("/ready").headers["X-FinScope-Workers"] == "ACTIVE"
        original = list(started)
        assert len(original) == 21 and sum(cancel for _, cancel in original) == 3
        with TestClient(second) as b:
            pending = b.get("/ready")
            assert pending.status_code == 200 and pending.headers["X-FinScope-Workers"] == "STANDBY"
            assert b.get("/health").json()["status"] == "UP"
            assert started == original and len(boots) == len(registrations) == 1
            stack.close()
            until = time.monotonic() + 5
            while time.monotonic() < until:
                response = b.get("/ready")
                if response.headers["X-FinScope-Workers"] not in ("STARTING", "STANDBY"):
                    break
                time.sleep(.02)
            assert response.status_code == (503 if fail else 200)
            assert response.headers["X-FinScope-Workers"] == ("FAILED" if fail else "ACTIVE")
            assert len(boots) == 2 and len(registrations) == (1 if fail else 2)
            assert started == (original if fail else original * 2)
