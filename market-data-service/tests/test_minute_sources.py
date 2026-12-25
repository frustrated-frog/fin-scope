"""Reconcile all shared quote attempts with the inputs that entered each book."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_closed_minute_routes import PREVIOUS, TARGET, routing
from test_minute_freshness import BACKUP, END, STALE, A, B, account, bar, response

from finscope_market_data.models import ProviderAttempt, QualityStatus
from finscope_market_data.paper import (
    decision_inputs,
    minute_poll,
    minute_review,
    minute_sources,
)
from finscope_market_data.paper import lab as module
from finscope_market_data.providers.base import ProviderError

DAY = END.date().isoformat()


def review(db, now):
    result = minute_review.review(db, DAY, as_of=now)
    return result, {slot["at"]: slot for slot in result["slots"]}


@pytest.mark.parametrize(("volume_lots", "fills"), [(10, 0), (1000, 1)])
async def test_backup_recovery_keeps_both_polls_and_respects_capacity(tmp_path, monkeypatch, volume_lots, fills):
    now = END + timedelta(seconds=35)
    recovered = [*TARGET[:-1], volume_lots]
    router, http = routing(tmp_path, [PREVIOUS], [PREVIOUS], [PREVIOUS], [recovered])
    router._now_provider = lambda: now
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        result, slots = review(db, now)
        assert slots["14:05"]["decision"] is None
        assert result["feed"]["outcomes"] == {"UNAVAILABLE": 1}
        assert result["feed"]["routes"] == {"primary": {"LATE_BAR": 1}, "standby": {"LATE_BAR": 1}}
        previous = (END - timedelta(minutes=5)).isoformat()
        assert slots["14:05"]["batch"]["latest"] == previous
        assert slots["14:05"]["coverage"] == {"runs": 1, "requested": 1, "received": 1, "current": 0}
        assert result["feed"]["delayedThrough"] == {"primary": previous, "standby": previous}
        assert not slots["14:00"]["feed"] and result["snapshots"] == 0
    now += timedelta(seconds=25)
    await lab.tick()
    assert http.routes == [0, 1, 0, 1]
    with lab.db() as db:
        result, slots = review(db, now)
        slot = slots["14:05"]
        assert result["feed"] == slot["feed"]
        assert result["feed"]["tracked"] == result["polls"]["runs"] == 2
        assert result["feed"]["requested"] == 2
        assert result["feed"]["routes"] == {"primary": {"LATE_BAR": 2}, "standby": {"LATE_BAR": 1, "OK": 1}}
        assert result["feed"]["routeStats"]["primary"]["samples"] == 2
        assert result["feed"]["routeStats"]["standby"]["ok"] == 1
        receipts = list(minute_sources.read(db, DAY).values())
        assert [r["passed"] for r in receipts] == [{}, {"FRESH_FALLBACK": [A.code]}]
        assert "passed" not in result["feed"] and "timings" not in result["feed"]
        assert result["feed"]["outcomes"] == {"UNAVAILABLE": 1, "FRESH_FALLBACK": 1}
        assert slot["coverage"] == {"runs": 2, "requested": 2, "received": 2, "current": 1}
        assert slot["batch"]["account"]["outcome"] == "COMMITTED"
        assert slot["decision"]["inputs"] == {
            "expected": 1, "used": 1, "primary": 0, "standby": 1, "cached": 0, "unusedCached": 0, "unknown": 0,
        }
        assert slot["decision"]["fills"] == fills
        if not fills:
            assert slot["decision"]["rejected"] == {"本根成交量的 5% 不足一个交易单位": 1}
        assert not minute_sources.read(db, "2026-12-24")
    await router.aclose()


async def test_both_routes_down_and_identical_cached_label_distinguish_origin_from_current_attempt(tmp_path, monkeypatch):
    now = END + timedelta(seconds=10)
    router, http = routing(tmp_path, [TARGET], ProviderError("TIMEOUT", "hidden"),
                           ProviderError("CONNECTION_ERROR", "hidden"), threshold=1)
    router._now_provider = lambda: now
    lab = module.PaperLab(tmp_path / "paper.db", lambda: router)
    account(lab, [A])
    monkeypatch.setattr(module, "stamp", lambda: now)
    assert await lab.bars(A.code, expected=END)
    for _ in range(2):
        now += timedelta(seconds=25)
        await lab.tick()
    assert http.routes == [0, 0, 1]
    with lab.db() as db:
        result, slots = review(db, now)
        feed = result["feed"]
        assert feed["outcomes"] == {"STALE_FALLBACK": 2}
        assert feed["routes"] == {"primary": {"TIMEOUT": 1, "CIRCUIT_OPEN": 1},
                                  "standby": {"CONNECTION_ERROR": 1, "CIRCUIT_OPEN": 1}}
        assert feed["maxStaleSeconds"] == 50
        assert slots["14:05"]["coverage"] == {"runs": 2, "requested": 2, "received": 2, "current": 0}
        assert slots["14:05"]["decision"] is None
        evidence = minute_sources.read(db, DAY)
        assert "hidden" not in json.dumps(evidence)
        assert evidence[now.isoformat()]["failures"] == {
            "primary/CIRCUIT_OPEN": [A.code], "standby/CIRCUIT_OPEN": [A.code],
        }
        assert evidence[now.isoformat()]["maxDurationMs"] is None
        assert evidence[now.isoformat()]["timings"] == evidence[now.isoformat()]["passed"] == {}
        for entry in feed["routeStats"].values():
            assert (entry["attempts"], entry["skipped"], entry["samples"]) == (1, 1, 1)
    await router.aclose()


def test_outcomes_are_exclusive_and_source_evidence_has_a_bounded_vocabulary(tmp_path):
    now = END + timedelta(seconds=2)
    envelope = response(A, now, BACKUP, [bar()])
    envelope.attempts = [
        ProviderAttempt(provider_code="private", provider_family="secret", success=False, duration_ms=4,
                        error_type="untrusted-text", error_message="hidden"),
        ProviderAttempt(provider_code="TENCENT_MINUTE_PRIMARY", provider_family="TENCENT", success=False,
                        duration_ms=131, error_type="HTTP_503"),
        ProviderAttempt(provider_code="TENCENT_MINUTE_STANDBY", provider_family="TENCENT", success=True, duration_ms=32),
    ]
    window = decision_inputs.QuoteWindow([bar()], envelope, expected=END)
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        minute_poll.start(db, now)
        for _ in range(2):
            minute_sources.record(db, now, {A.code, B.code, "600010"}, {
                A.code: window, B.code: RuntimeError("secret"),
            }, {"600010"}, set())
        rows = minute_sources.read(db, DAY)
        assert all(x not in json.dumps(rows) for x in ["private", "secret", "untrusted-text", "hidden"])
        assert rows[now.isoformat()]["passed"] == {}
        feed = minute_sources.summarize(rows.values())
        stats = feed.pop("routeStats")
        assert stats["primary"] == {
            "attempts": 1, "ok": 0, "skipped": 0, "samples": 1, "p50Ms": 131, "p95Ms": 131, "maxMs": 131,
        }
        assert stats["standby"]["p95Ms"] == 32 and stats["other"]["p95Ms"] == 4
        assert feed == {
            "requested": 3, "tracked": 1, "maxStaleSeconds": None, "maxDurationMs": 131,
            "routes": {"primary": {"HTTP_5XX": 1}, "standby": {"OK": 1}, "other": {"OTHER": 1}},
            "outcomes": {"OUTSIDE_WINDOW": 1, "FETCH_ERROR": 1, "TIMEOUT": 1},
        }


def test_route_latency_uses_attempt_weights_and_does_not_impute_unmeasured_or_skipped_events(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        for offset, ms in [(5, [999]), (30, list(range(19)))]:
            at = END + timedelta(seconds=offset)
            minute_poll.start(db, at)
            data = {}
            for i, duration in enumerate(ms):
                code = str(600000 + i)
                traces = [("primary", "TIMEOUT" if duration == 999 else "OK", duration, None)]
                if duration == 999:
                    traces.append(("standby", "LOCAL_QUEUE_TIMEOUT", 5000, None))
                data[code] = SimpleNamespace(route_trace=traces, blocked="UNAVAILABLE")
            minute_sources.record(db, at, set(data), data, set(), set())
        receipts = list(minute_sources.read(db, DAY).values())
    legacy = {"outcomes": {"UNAVAILABLE": 3}, "maxStaleSeconds": None, "maxDurationMs": 200,
              "routes": {"primary": {"TIMEOUT": 1}, "standby": {"REQUEST_BUDGET_EXCEEDED": 2}}}
    feed = minute_sources.summarize([*receipts, legacy])
    assert feed["maxDurationMs"] == 999
    assert feed["routeStats"] == {
        "primary": {"attempts": 21, "ok": 19, "skipped": 0, "samples": 20, "p50Ms": 9, "p95Ms": 18, "maxMs": 999},
        "standby": {"attempts": 0, "ok": 0, "skipped": 3, "samples": 0, "p50Ms": None, "p95Ms": None, "maxMs": None},
    }
    assert minute_sources.summarize([legacy])["routeStats"]["primary"]["p50Ms"] is None


async def test_old_poll_without_route_table_never_infers_success_from_label_or_companion(tmp_path, monkeypatch):
    now = END + timedelta(seconds=270)

    async def fetch(capability, symbol, **kwargs):
        return response(symbol, now, QualityStatus.FRESH_PRIMARY if symbol == A else STALE, [bar(symbol)])

    lab = module.PaperLab(tmp_path / "paper.db", lambda: SimpleNamespace(fetch=fetch))
    account(lab, [A, B])
    monkeypatch.setattr(module, "stamp", lambda: now)
    await lab.tick()
    with lab.db() as db:
        db.execute("DROP TABLE paper_minute_source_poll")
        db.execute("INSERT INTO paper_version SELECT 77,'other',spec,history,created FROM paper_version WHERE id=1")
        db.execute("INSERT INTO paper_point SELECT 77,at,point FROM paper_point WHERE id=1")
        old = decision_inputs.encode({A.code: [bar()], B.code: [bar(B)]}, [A.code, B.code], now, now,
                                     sources={A.code: {"quality_status": "STALE_FALLBACK"}})
        db.execute("INSERT INTO paper_decision_input VALUES(77,?,?)", (END.isoformat(), old))
        before = db.total_changes
        result = minute_review.review(db, DAY, as_of=now, comparison_id=77)
        assert db.total_changes == before
        slot = result["slots"][-1]
        assert result["feed"] is None and slot["feed"] is None
        assert result["polls"]["runs"] == 1 and slot["coverage"]["current"] == 1
        assert slot["decision"]["inputs"] == {
            "expected": 2, "used": 1, "primary": 1, "standby": 0, "cached": 0, "unusedCached": 1, "unknown": 0,
        }
        assert result["comparison"] == {"id": 77, "inputs": {"14:05": {
            "expected": 2, "used": 2, "primary": 0, "standby": 0, "cached": 1, "unusedCached": 0, "unknown": 1,
        }}}
        db.execute("DELETE FROM paper_decision_input WHERE id=77")
        assert minute_sources.comparison(db, DAY, 77)["inputs"] == {"14:05": None}
        assert minute_sources.comparison(db, DAY, 1) is None


async def test_old_and_new_rounds_in_same_slot_count_tracked_subset_only(tmp_path, monkeypatch):
    now = END + timedelta(seconds=10)
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    monkeypatch.setattr(module, "stamp", lambda: now)
    with lab.db() as db:
        minute_poll.start(db, now)
    now += timedelta(seconds=25)
    await lab.tick()
    with lab.db() as db:
        result, slots = review(db, now)
        assert slots["14:05"]["polls"] == 2
        assert slots["14:05"]["coverage"]["runs"] == result["feed"]["tracked"] == 1
        assert result["feed"]["requested"] == 0
        assert result["polls"]["runs"] == 2


def test_history_lists_poll_only_days_and_rounds_without_requiring_an_ai_proposal(tmp_path, monkeypatch):
    now = END + timedelta(minutes=6)
    monkeypatch.setattr(module, "stamp", lambda: now)
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    app = FastAPI()
    app.include_router(lab.routes())
    path = "/v1/paper/versions/desk-studies"
    query = {"mode": "minuteSources", "version": 1}
    with TestClient(app) as client:
        assert client.post(path, json=query).json() == {"days": [], "audit": None}
        with lab.db() as db:
            for stamp in (now - timedelta(days=1), END + timedelta(seconds=1), END + timedelta(seconds=4),
                          END + timedelta(seconds=30), now + timedelta(days=1)):
                minute_poll.start(db, stamp)
                minute_poll.stage(db, stamp, stamp, "EVALUATING", requested=1, received=1,
                                  current_quotes=0, latest=(END - timedelta(minutes=5)).isoformat())
                minute_poll.account_attempt(db, stamp, 1, (minute_poll.AccountOutcome.NO_FRESH_BAR, None), stamp)
            tracked = END + timedelta(seconds=30)
            minute_sources.record(db, tracked, {A.code}, {}, {A.code}, set())
        report = client.post(path, json=query).json()
        assert report["days"] == [DAY, "2026-12-24"]
        audit = report["audit"]
        assert audit["day"] == DAY and "missed" not in audit
        assert audit["polls"]["runs"] == 3 and audit["polls"]["outsideWindow"] == 1
        rounds = audit["slots"][-2]["rounds"]
        assert len(rounds) == 2 and rounds[0]["account"] == "NO_FRESH_BAR"
        assert rounds[0]["current"] == 0 and "outcomes" not in rounds[0]
        assert rounds[1]["started"] == tracked.isoformat() and rounds[1]["outcomes"] == {"TIMEOUT": 1}
        prior = client.post(path, json={**query, "date": "2026-12-24"}).json()["audit"]
        assert prior["day"] == "2026-12-24" and prior["feed"] is None
        assert client.post(path, json={**query, "date": "2026-12-23"}).json()["audit"] is None
        assert client.post(path, json={**query, "date": "2026-12-32"}).status_code == 422
        assert client.post(path, json={**query, "version": 2}).status_code == 422


async def test_skip_out_of_window_fetches_and_reconcile_the_book_after_market_close(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    fetch, reconcile = AsyncMock(), Mock()
    monkeypatch.setattr(lab, "bars", fetch)
    monkeypatch.setattr(minute_poll, "reconcile_closed", reconcile)
    monkeypatch.setattr(module, "stamp", lambda: now)
    for hour, minute, second in [(9, 35, 2), (10, 5, 1), (11, 35, 50), (13, 5, 0), (14, 10, 2), (15, 5, 3)]:
        now = END.replace(hour=hour, minute=minute, second=second)
        assert minute_poll.expected_bar(now) is None
        assert minute_poll.quote_budget(now, now) == 0
        await lab.tick()
    fetch.assert_not_awaited()
    reconcile.assert_called_once()
    assert reconcile.call_args.args[1] == now
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_minute_poll").fetchone()[0] == 0
    assert minute_poll.expected_bar(END + timedelta(minutes=5)) == END
    assert minute_poll.expected_bar(END + timedelta(minutes=5, seconds=3)) == END + timedelta(minutes=5)
