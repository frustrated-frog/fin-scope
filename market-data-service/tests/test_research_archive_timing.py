from datetime import date, datetime
import sqlite3
from threading import get_ident

import pytest

from finscope_market_data import research_archive as history

DAY = date(2026, 12, 29)


def at(clock, day=DAY):
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=history.ZONE)


def test_postclose_wakeup_bounds_normal_delay_failures_overruns_and_weekends():
    assert history.refresh_delay(at("16:30"), at("16:45"), False) == 4500
    assert history.refresh_delay(at("14:00"), at("14:15"), False) == 10800
    assert history.refresh_delay(at("17:45"), at("17:46"), True) == 840
    assert history.refresh_delay(at("17:45"), at("18:05"), False) == 1
    assert history.refresh_delay(at("18:00"), at("18:05"), False) == 10800
    assert history.refresh_delay(at("18:00"), at("18:05"), True) == 3600
    saturday = date(2026, 12, 26)
    assert history.refresh_delay(at("17:45", saturday), at("17:50", saturday), False) == 10800


class Client:
    def __init__(self, **kwargs):
        self.closed = False

    async def aclose(self):
        self.closed = True


def quote(code):
    return code, "sample", 100., 12., 1.5


async def test_latest_close_first_short_page_is_retryable_and_complete_copy_is_immutable(tmp_path, monkeypatch):
    client = Client()
    monkeypatch.setattr(history, "ProviderHttpClient", lambda **kwargs: client)
    monkeypatch.setattr(history, "quarter_ends", lambda *_: [date(2026, 9, 30)])
    requests = []
    rows = [quote("600380")]

    async def fetch(_, kind, day):
        requests.append((kind, day))
        if kind == "valuation":
            return rows.copy()
        raise TypeError("malformed financial release")

    monkeypatch.setattr(history, "partition", fetch)
    failures = await history.sync(tmp_path, DAY, DAY, min_values=2)
    assert requests[0] == failures[0] == ("valuation", DAY) and client.closed
    assert not history.partition_log(tmp_path / history.DB_NAME)
    rows.append(quote("600000"))
    failures = await history.sync(tmp_path, DAY, DAY, min_values=2)
    assert all(kind != "valuation" for kind, _ in failures)
    requests.clear()
    await history.sync(tmp_path, DAY, DAY, min_values=2)
    assert all(kind != "valuation" for kind, _ in requests)
    with sqlite3.connect(tmp_path / history.DB_NAME) as db:
        assert db.execute("select count(*) from valuation").fetchone() == (2,)


async def test_up_to_date_sync_uses_no_http_client_and_opens_sqlite_off_loop(tmp_path, monkeypatch):
    main = get_ident()
    threads = []

    def logged(path):
        threads.append(get_ident())
        return {("valuation", str(DAY)): str(DAY)}

    monkeypatch.setattr(history, "quarter_ends", lambda *_: [])
    monkeypatch.setattr(history, "partition_log", logged)
    monkeypatch.setattr(history, "ProviderHttpClient", lambda **kwargs: pytest.fail("no HTTP expected"))
    assert await history.sync(tmp_path, DAY, DAY) == []
    assert len(threads) == 1 and threads[0] != main


async def test_filing_only_never_requests_any_quote(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "quarter_ends", lambda *_: [])
    monkeypatch.setattr(history, "previous_session", lambda *_: pytest.fail("no calendar lookup"))
    assert await history.sync(tmp_path, DAY, DAY, filings_only=True) == []
