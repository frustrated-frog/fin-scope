"""Trading-session power assertions and stale quote handling across a host suspension."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from finscope_market_data.paper import lab as module
from finscope_market_data.paper import minute_poll
from finscope_market_data.paper.lab import PaperLab

START = datetime.fromisoformat("2026-12-17T10:22:32+08:00")
RESUME = START.replace(minute=37, second=49)


@pytest.mark.parametrize("stamp", [
    "10T09:45", "14T10:40", "16T10:30", "17T10:25", "17T10:45", "17T11:00",
])
def test_ac_guard_covers_historical_missed_closes_through_last_morning_retry(stamp):
    now = datetime.fromisoformat("2026-12-" + stamp + ":03.500000+08:00")
    duration = minute_poll.system_guard_seconds(now)
    assert now.replace(microsecond=0) + timedelta(seconds=duration) == now.replace(
        hour=11, minute=37, second=0, microsecond=0
    )


def test_guard_does_not_hold_lunch_evenings_or_holidays():
    for hour, minute in [(8, 59), (11, 37), (12, 59), (15, 7)]:
        assert not minute_poll.system_guard_seconds(START.replace(hour=hour, minute=minute))
    assert minute_poll.system_guard_seconds(START.replace(hour=11, minute=36, second=59)) == 1
    assert minute_poll.system_guard_seconds(START.replace(hour=15, minute=6, second=59)) == 1
    assert not minute_poll.system_guard_seconds(START.replace(day=19))
    assert not minute_poll.system_guard_seconds(START.replace(month=10, day=1))


async def test_resume_in_new_session_releases_previous_assertion_and_renews_for_remaining_time(monkeypatch):
    stop = asyncio.Event()
    morning = Mock(returncode=None, wait=AsyncMock())
    afternoon = Mock(returncode=None, wait=AsyncMock())
    clock = Mock(side_effect=[START, START.replace(hour=13, minute=45, second=0)])
    spawn = AsyncMock(side_effect=[morning, afternoon])

    async def step(stop, delay):
        if spawn.await_count == 2:
            stop.set()

    monkeypatch.setattr(minute_poll.sys, "platform", "darwin")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(minute_poll, "wait_for_poll", step)
    await minute_poll.guard_trading_hours(stop, clock, system_sleep=True)
    assert spawn.await_args.args[:4] == ("/usr/bin/caffeinate", "-s", "-t", str(82 * 60))
    for process in (morning, afternoon):
        process.terminate.assert_called_once()
        process.wait.assert_awaited_once()


async def test_resume_stops_waiting_for_old_poll_even_if_loop_clock_barely_advanced(monkeypatch):
    clock = Mock(side_effect=[0, 0, 917])
    monkeypatch.setattr(minute_poll, "time", SimpleNamespace(time=clock))
    monkeypatch.setattr(minute_poll, "RESUME_CHECK_SECONDS", .001)
    await asyncio.wait_for(minute_poll.wait_for_poll(asyncio.Event(), 25), timeout=1)
    assert clock.call_count == 3


async def test_resume_drops_old_batch_but_keeps_the_early_progress(monkeypatch):
    now = START
    release = asyncio.Event()
    cleanup = asyncio.Event()
    progress = []

    async def fetch(code):
        nonlocal now
        if code == "early":
            return ["current"]
        if code == "late":
            await release.wait()
            now = RESUME
            return ["stale"]
        try:
            await asyncio.Event().wait()
        finally:
            cleanup.set()

    def received(data, arrived):
        progress.append(arrived)
        release.set()

    monkeypatch.setattr(minute_poll, "time", SimpleNamespace(time=lambda: now.timestamp()))
    result, expired = await asyncio.wait_for(
        minute_poll.quote_batch(["early", "late", "hung"], fetch, timeout=151, on_progress=received), timeout=1
    )
    assert result == {"early": ["current"]}
    assert progress == [{"early"}]
    assert expired == {"late", "hung"}
    assert cleanup.is_set()


async def test_resume_during_batch_does_not_forward_stale_portfolio_quotes_or_create_points(tmp_path, monkeypatch):
    now = START
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    rows = [(1, 0, None, {}, {"book": {"positions": {"600001": {}}}, "orders": []})]
    update = AsyncMock()
    monkeypatch.setattr(module, "stamp", lambda: now)
    monkeypatch.setattr(module.managed_portfolio, "running", lambda _: rows)
    monkeypatch.setattr(module.managed_portfolio, "update_accounts", update)
    monkeypatch.setattr(module.portfolio_signals, "subscriptions", AsyncMock(return_value=({}, set())))
    monkeypatch.setattr(minute_poll, "time", SimpleNamespace(time=lambda: now.timestamp()))

    async def fetch(code):
        nonlocal now
        end = now.replace(minute=now.minute // 5 * 5, second=0)
        now = RESUME
        return [SimpleNamespace(observed_at=end)]

    monkeypatch.setattr(lab, "bars", fetch)
    await lab.tick()
    update.assert_not_awaited()
    with lab.db() as db:
        assert db.execute("SELECT timed_out FROM paper_minute_poll").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM paper_point").fetchone()
    await lab.tick()
    update.assert_awaited_once()
    assert update.await_args.args[3] == RESUME
