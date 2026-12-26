import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event, Thread

from test_overnight_automation import flow


def test_scheduler_wakes_at_tail_quote_boundary_without_busy_waiting():
    from finscope_market_data.overnight import automation

    for minute in (30, 45):
        at = datetime(2026, 12, 22, 14, minute, 12, 500000)
        assert automation._poll_delay(at) == 7.5
        assert automation._poll_delay(at.replace(second=20)) == automation.POLL_SECONDS
    assert automation._poll_delay(datetime(2026, 12, 22, 9, 35)) == 3
    assert automation._poll_delay(datetime(2026, 12, 22, 15, 0)) == automation.POLL_SECONDS


def test_prediction_scheduler_does_not_wait_for_shared_executor(flow, monkeypatch):
    from finscope_market_data.overnight import automation
    auto, now, calls, scans = flow
    now[0] = datetime(2026, 11, 11, 14, 40)
    entered, release = Event(), Event()
    def blocking_background():
        entered.set()
        assert release.wait(5)
    async def until(predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(.01)
    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        background = loop.run_in_executor(None, blocking_background)
        stop = asyncio.Event()
        task = None
        try:
            await until(entered.is_set)
            task = asyncio.create_task(auto.run(stop))
            await until(lambda: auto.store.job('2026-11-11|SCAN|14:45') is not None)
            now[0] = now[0].replace(minute=45, second=20)
            await until(lambda: bool(calls))
            assert calls[0].cutoff == '14:45' and not background.done()
            assert auto.store.get('heartbeat')['queueDelaySeconds'] is not None
        finally:
            stop.set()
            release.set()
            if task:
                await task
            await background
    monkeypatch.setattr(automation, 'POLL_SECONDS', .01)
    asyncio.run(scenario())


def test_gap_is_recorded_without_guessing_cause_or_backfilling(flow):
    auto, now, calls, _ = flow
    now[0] = datetime(2026, 11, 11, 14, 35)
    auto.tick()
    now[0] = now[0].replace(minute=54)
    auto.tick()
    job = auto.store.job('2026-11-11|TAIL|14:45')
    assert job['status'] == 'MISSED' and not calls
    assert job['reasonCode'] == 'SCAN_NOT_READY'
    assert job['windowDiagnostic']['gapSeconds'] == 19 * 60
    assert job['windowDiagnostic']['scanStatus'] == 'NOT_STARTED'
    auto.tick()
    assert auto.store.job(job['key']) == job


def test_wake_inside_second_slot_records_both_missing_scans_without_replacing_them(flow):
    auto, now, calls, scans = flow
    now[0] = datetime(2026, 12, 22, 13, 46, 10)
    auto.tick()
    now[0] = datetime(2026, 12, 22, 14, 45, 7)
    auto.tick()
    for cutoff in ('14:30', '14:45'):
        job = auto.store.job(f'2026-12-22|TAIL|{cutoff}')
        assert job['status'] == 'MISSED' and job['reasonCode'] == 'SCAN_NOT_READY'
        assert job['windowDiagnostic']['gapSeconds'] == 3537
        assert job['windowDiagnostic']['scanStatus'] == 'NOT_STARTED'
    now[0] = now[0].replace(minute=55)
    auto.tick()
    assert auto.store.job(job['key']) == job
    assert not calls and not scans


def test_concurrent_ticks_do_not_queue_duplicate_work(flow, monkeypatch):
    auto, _, _, _ = flow
    entered, release = Event(), Event()
    calls = []
    def blocked(queued_at):
        calls.append(True)
        entered.set()
        assert release.wait(3)
    monkeypatch.setattr(auto, '_tick', blocked)
    thread = Thread(target=auto.tick)
    thread.start()
    try:
        assert entered.wait(2)
        auto.tick()
        assert calls == [True]
    finally:
        release.set()
        thread.join(2)


def test_persistent_heartbeat_lock_retries_then_processes_the_pending_window(flow, monkeypatch):
    import sqlite3
    from finscope_market_data.overnight import automation

    auto, now, _, scans = flow
    now[0] = datetime(2026, 11, 11, 14, 40)
    put = auto.store.put
    failures = []

    def locked(key, value):
        if key == 'heartbeat' and len(failures) < 3:
            failures.append(value)
            raise sqlite3.OperationalError('database is locked')
        put(key, value)

    monkeypatch.setattr(auto.store, 'put', locked)
    monkeypatch.setattr(automation, 'POLL_SECONDS', .01)

    async def scenario():
        stop = asyncio.Event()
        task = asyncio.create_task(auto.run(stop))
        try:
            async with asyncio.timeout(3):
                while not auto.store.get('heartbeat') or not auto.store.get('heartbeat').get('processedAt'):
                    await asyncio.sleep(.01)
        finally:
            stop.set()
            await task

    asyncio.run(scenario())
    assert len(failures) == 3
    assert len(scans) == 1


def test_restart_recovers_orphan_scan_before_cutoff_but_old_worker_cannot_publish(flow):
    auto, now, _, scans = flow
    orphan = auto.store.claim('2026-09-21|SCAN|14:30', now[0], {'phase': 'DISCOVER'})
    now[0] = now[0].replace(minute=21)
    auto.tick()
    assert not scans
    now[0] = now[0].replace(minute=22)
    auto.tick()
    auto.store.finish(orphan, now[0], status='FAILED')
    assert len(scans) == 1
    assert auto.store.job(orphan['key'])['status'] == 'COMPLETED'
