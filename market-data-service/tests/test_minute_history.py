"""Opt-in review of earlier ordinary sessions must never fill or change a checkpoint."""
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_minute_freshness import A, account
from test_minute_orders import fill, record, signal
from test_minute_watch import FRIDAY, MONDAY, PATH, QUERY, at, run

from finscope_market_data.paper import lab as module
from finscope_market_data.paper import minute_execution, minute_watch

TUESDAY = "2026-12-29"
WEDNESDAY = "2026-12-30"
START = at(WEDNESDAY, "08:45")


@pytest.fixture
def lab(tmp_path):
    lab = module.PaperLab(tmp_path / "history.db", lambda: None)
    account(lab, [A])
    event = signal("14:05")
    with lab.db() as db:
        record(db, "14:05", event)
        record(db, "14:15", fill(event))
    return lab


def existing(lab):
    with lab.db() as db:
        return {name: [tuple(row) for row in db.execute("SELECT * FROM " + name)] for name in
                ("paper_minute_watch", "paper_minute_checkpoint", "paper_point", "paper_account")}


def test_history_does_not_replace_or_extend_the_actual_sequence(lab, monkeypatch):
    run(lab, START)
    before = existing(lab)
    monkeypatch.setattr(module, "stamp", lambda: START)
    app = FastAPI()
    app.include_router(lab.routes())
    with TestClient(app) as client:
        current = client.post(PATH, json=QUERY).json()
        assert current["pastDays"] == [MONDAY, FRIDAY]
        assert current["report"]["day"] == TUESDAY
        old = client.post(PATH, json={**QUERY, "date": FRIDAY}).json()
        assert old["recent"] == current["recent"] and old["checks"] == []
        assert old["expected"] == current["expected"] and old["status"] == "CURRENT"
        report = old["report"]
        assert report["day"] == FRIDAY and report["session"] == "HISTORY" and report["reconstructed"]
        assert report["orders"]["source"] == "LEDGER" and report["orders"]["outcomes"] == {"FILLED": 1}
        assert report["orders"]["rows"][0]["resultAt"] == "14:15"
        assert report["through"] == "15:00" and len(report["windows"]) == 48
        dark = client.post(PATH, json={**QUERY, "date": MONDAY}).json()
        assert dark["report"]["totals"]["missing"] == 48 and dark["report"]["polls"]["runs"] == 0
        assert dark["report"]["result"] == "REVIEW" and not dark["checks"]
        assert client.post(PATH, json=QUERY).json() == current
    assert existing(lab) == before


def test_dashboard_never_runs_a_new_review_for_started_missing_or_ineligible_days(lab, monkeypatch):
    assert minute_watch.inspect(lab, START, FRIDAY)["report"] is None
    run(lab, START)
    with lab.db() as db:
        db.execute("DELETE FROM paper_minute_checkpoint")
    before = existing(lab)

    def unexpected(*args, **kwargs):
        pytest.fail("Only an explicit earlier ordinary session may be evaluated")

    monkeypatch.setattr(minute_execution, "evaluate", unexpected)
    now = at(WEDNESDAY, "15:30")
    for day in (None, "2026-12-24", "2026-12-26", TUESDAY, WEDNESDAY, "2026-12-31"):
        state = minute_watch.inspect(lab, now, day)
        assert state["status"] == "OVERDUE"
        assert not state["report"] and not state["recent"] and not state["checks"]
        assert state["pastDays"] == [MONDAY, FRIDAY]
    assert existing(lab) == before


def test_cross_day_accounts_and_paused_sessions_do_not_create_history(lab):
    with lab.db() as db:
        db.execute("UPDATE paper_account SET lifecycle='PAUSED'")
        db.executemany("INSERT INTO paper_point VALUES(1,?,'{}')",
                       [("2026-12-00T09:35:00+08:00",), ("2026-12-26T09:35:00+08:00",)])
    run(lab, START)
    state = minute_watch.inspect(lab, START)
    assert state["pastDays"] == [FRIDAY]
    with lab.db() as db:
        db.execute("UPDATE paper_version SET spec=json_set(spec,'$.rule.crossCadence','daily')")
    state = minute_watch.inspect(lab, START, FRIDAY)
    assert state["pastDays"] == [] and not state["report"]


def test_unreadable_earlier_checkpoint_is_not_replaced_by_a_new_history_review(lab):
    run(lab, START)
    with lab.db() as db:
        db.execute("UPDATE paper_minute_checkpoint SET day=?, report=X'00'", (FRIDAY,))
    old = minute_watch.inspect(lab, START, FRIDAY)
    assert old["status"] == "UNREADABLE" and not old["report"]
    assert len(old["checks"]) == 1 and old["pastDays"] == [MONDAY]


def test_historical_decode_is_outside_the_read_transaction_and_never_writes(lab, monkeypatch):
    run(lab, START)
    original_db = lab.db
    original_evaluate = minute_execution.evaluate
    reading = False

    @contextmanager
    def read_only():
        nonlocal reading
        with original_db() as db:
            db.execute("PRAGMA query_only=ON")
            reading = True
            yield db
            reading = False

    def evaluate(*args, **kwargs):
        assert not reading
        return original_evaluate(*args, **kwargs)

    monkeypatch.setattr(lab, "db", read_only)
    monkeypatch.setattr(minute_execution, "evaluate", evaluate)
    assert minute_watch.inspect(lab, START, FRIDAY)["report"]["totals"]["points"] == 2
