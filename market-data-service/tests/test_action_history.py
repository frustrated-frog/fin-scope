import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from finscope_market_data.health import ProviderHealthRegistry
from finscope_market_data.models import (
    CorporateAction,
    CorporateActionsData,
    DataCapability,
    StockSymbol,
)
from finscope_market_data.paper import action_history, cross_rights
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.fuyao import FuyaoMarketDataProvider
from finscope_market_data.router import ProviderRouter
from finscope_market_data.snapshot_store import SnapshotStore

CODE = "600000"
STOCK = StockSymbol(market="SH", code=CODE)
DAY = "2026-12-18"
KEY = DAY + "/" + CODE
AFTER = datetime.fromisoformat(DAY + "T18:02:03+08:00")


def raw(day="2026-07-16"):
    stamp = datetime.fromisoformat(day + "T00:00:00+08:00")
    return {
        "ticker": CODE,
        "thscode": CODE + ".SH",
        "item": [
            {
                "ex_date_ms": int(stamp.timestamp() * 1000),
                "ticker": CODE,
                "dividend_per_share": 0.42,
                "per_share_bonus": 0,
            }
        ],
    }


def build(tmp_path, api):
    provider = FuyaoMarketDataProvider(api=api)
    router = ProviderRouter(
        [provider],
        SnapshotStore(tmp_path / "snap.db"),
        ProviderHealthRegistry(1),
        now_provider=lambda: AFTER,
        retry_delay_seconds=0,
    )
    return PaperLab(tmp_path / "lab.db", lambda: router), provider


async def test_full_history_shared_between_books_and_scoped_to_requested_dates(tmp_path):
    api = SimpleNamespace(get_data=AsyncMock(return_value=raw()))
    paper, _ = build(tmp_path, api)
    batches = await asyncio.gather(*(paper.action_events(CODE, d, DAY) for d in [DAY, "2026-07-01", DAY]))
    assert batches[0] == batches[2] == []
    assert batches[1][0]["dividend_per_share"] == 0.42
    api.get_data.assert_awaited_once_with(
        "/api/a-share/corporate-actions/adjustment-factors", {"thscode": CODE + ".SH"}
    )
    history = await paper.full_action_history(CODE)
    assert history.evidence(DAY, DAY)["exDates"] == []
    assert history.evidence("2026-07-15", DAY)["exDates"] == ["2026-07-16"]
    assert history.select(DAY, "2026-12-19") is None
    then, entry = paper.action_history.entries[CODE]
    paper.action_history.entries[CODE] = (then - timedelta(days=1), entry)
    await paper.action_events(CODE, DAY, DAY)
    assert api.get_data.await_count == 2


async def test_no_record_is_unknown_and_does_not_open_circuit_or_retry(tmp_path):
    api = SimpleNamespace(
        get_data=AsyncMock(
            side_effect=[ProviderError("FUYAO_3002", "No adjustment events for thscode=600000.SH"), raw()]
        )
    )
    paper, provider = build(tmp_path, api)
    assert await paper.full_action_history(CODE) is None
    assert await paper.full_action_history(CODE) is None
    assert paper.router().health.is_available(provider, DataCapability.CORPORATE_ACTIONS)
    assert api.get_data.await_count == 1
    paper.action_history.entries.clear()
    assert await paper.full_action_history(CODE)
    assert api.get_data.await_count == 2


@pytest.mark.parametrize(
    "invalid",
    [
        {"ticker": "600100"},
        {"thscode": "600000.SZ"},
        {"item": []},
        {"item": [dict(raw()["item"][0], ticker="600100")]},
        {"item": [dict(raw()["item"][0], dividend_per_share="unknown")]},
        {"item": [dict(raw()["item"][0], ex_date_ms=1784131200)]},
        {"item": [*raw()["item"], dict(raw()["item"][0], per_share_bonus=1)]},
    ],
)
async def test_partial_mismatched_or_conflicting_data_cannot_clear_a_claim(tmp_path, invalid):
    api = SimpleNamespace(get_data=AsyncMock(return_value={**raw(), **invalid}))
    paper, _ = build(tmp_path, api)
    assert await paper.full_action_history(CODE) is None


async def test_stale_fallback_after_outage_and_generic_3002_do_not_confirm(tmp_path):
    api = SimpleNamespace(
        get_data=AsyncMock(side_effect=[raw(), ProviderError("FUYAO_3002", "no coverage", False)])
    )
    paper, provider = build(tmp_path, api)
    assert await paper.full_action_history(CODE)
    paper.action_history.entries.clear()
    assert await paper.full_action_history(CODE) is None
    assert not paper.router().health.is_available(provider, DataCapability.CORPORATE_ACTIONS)


def test_unknown_terms_are_retained_and_intraday_result_does_not_clear_a_close():
    result = CorporateActionsData(symbol=STOCK, items=[CorporateAction(ex_date=DAY)])
    packet = SimpleNamespace(
        data=result,
        quality_status="FRESH_PRIMARY",
        source_code=action_history.SOURCE,
        symbol=STOCK,
        retrieved_at=AFTER.replace(hour=11),
    )
    history = action_history.verified_history(packet, STOCK)
    assert history.select(DAY, DAY)[0]["termsKnown"] is False
    assert history.evidence(DAY, DAY) is None
    packet.retrieved_at = AFTER
    assert action_history.verified_history(packet, STOCK).evidence(DAY, DAY)["exDates"] == [DAY]


async def test_full_history_event_cannot_be_overridden_by_empty_coverage(tmp_path, monkeypatch):
    api = SimpleNamespace(get_data=AsyncMock(return_value=raw(DAY)))
    paper, _ = build(tmp_path, api)
    history = await paper.full_action_history(CODE)
    assert history.evidence(DAY, DAY)["exDates"] == [DAY]
    monkeypatch.setattr(cross_rights, "requests", lambda *_: {CODE: [(1, 0, KEY, DAY)]})
    monkeypatch.setattr(cross_rights, "verify", lambda *_: {"exDates": []})
    monkeypatch.setattr(cross_rights, "confirm", lambda *_: pytest.fail("conflicting coverage"))
    await cross_rights.recover(paper, DAY)


async def test_dated_confirmation_is_read_time_only_and_excludes_personal(tmp_path, monkeypatch):
    api = SimpleNamespace(get_data=AsyncMock(return_value=raw()))
    paper, _ = build(tmp_path, api)
    claim = {"day": DAY, "code": CODE, "verified": False, "shares": 100}
    raw_point = json.dumps({"unresolvedActions": [KEY], "equity": 1000, "cash": 100})
    with paper.db() as db:
        for i in (1, 2, 3):
            book = {
                "cash": 100,
                "positions": {},
                "crossPlan": {"day": "2026-12-21"},
                "entitlements": {KEY: claim},
            }
            if i == 3:
                book["personalProfile"] = {"gem": False}
            db.execute(
                "INSERT INTO paper_version VALUES(?,?,?,?,?)",
                (i, str(i), '{"rule":{"crossCadence":"DAILY"}}', "{}", DAY),
            )
            db.execute(
                "INSERT INTO paper_account(id,started,status,book) VALUES(?,?,?,?)",
                (i, DAY, "idle", json.dumps(book)),
            )
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, DAY + "T15:00:00+08:00", raw_point))
    monkeypatch.setattr(
        cross_rights,
        "datetime",
        SimpleNamespace(now=lambda zone: AFTER + timedelta(seconds=5), fromisoformat=datetime.fromisoformat),
    )
    await cross_rights.recover(paper, DAY)
    await cross_rights.recover(paper, DAY)
    assert api.get_data.await_count == 1
    with paper.db() as db:
        assert [r[0] for r in db.execute("SELECT point FROM paper_point")] == [raw_point] * 3
        for i, revision, content in db.execute("SELECT id,revision,book FROM paper_account"):
            stored = json.loads(content)
            assert revision == int(i != 3)
            assert stored["cash"] == 100 and stored["crossPlan"]["day"] == "2026-12-21"
            point = json.loads(raw_point)
            cross_rights.reconcile(db, i, [point], cutoff=AFTER)
            assert point["unresolvedActions"] == [KEY]
            cross_rights.reconcile(db, i, [point], cutoff=AFTER + timedelta(minutes=1))
            assert point["unresolvedActions"] == ([KEY] if i == 3 else [])
