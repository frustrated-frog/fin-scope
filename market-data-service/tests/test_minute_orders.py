"""Order-level evidence must come from the selected book and elapsed, same-day windows."""
import json
import zlib
from datetime import UTC, timedelta

import pytest
from test_minute_acceptance import AFTER, DAY, companion
from test_minute_execution import evaluate
from test_minute_freshness import A, END, account
from test_minute_ledger import point
from test_minute_order_windows import at

from finscope_market_data.paper import minute_poll, minute_watch
from finscope_market_data.paper.engine import EXPIRED_ORDER_REASON, INTERVAL
from finscope_market_data.paper.lab import PaperLab


@pytest.fixture
def lab(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A])
    with lab.db() as db:
        companion(db, lab, at("09:30"))
        db.execute("UPDATE paper_account SET started=?", (at("09:30").isoformat(),))
    return lab


def record(db, clock, *events, version=1, **fields):
    stamp = at(clock)
    data = dict(point(stamp, *events), **fields)
    db.execute("INSERT INTO paper_point VALUES(?,?,?)", (version, stamp.isoformat(), json.dumps(data)))


def signal(clock="10:30", seconds=11, **attrs):
    event = dict(action="信号", code=A.code, side="BUY", available=(at(clock) + timedelta(seconds=seconds)).isoformat())
    return dict(event, **attrs)


def fill(event, **attrs):
    return dict({**event, "action": "成交", "quantity": 200, "price": 10.1}, **attrs)


def test_only_observed_outcomes_and_elapsed_windows_can_be_counted(lab):
    event = signal(privateNote="not for output")
    with lab.db() as db:
        record(db, "10:30", event)
        record(db, "10:35")
        record(db, "10:40", fill(event), version=91)
        record(db, "10:45", dict(event, action="未成交", reason=EXPIRED_ORDER_REASON))
        before = db.total_changes
        waiting = evaluate(db, "10:35", at("10:40"))["orders"]
        assert waiting["outcomes"] == {"WAITING": 1}
        assert waiting["rows"][0]["windows"] == [{"at": "10:40", "state": "PENDING"}]
        lost, = evaluate(db, "10:40", at("10:45"))["orders"]["rows"]
        assert lost["windows"] == [{"at": "10:40", "state": "MISSING", "reason": "NO_POLL"}]
        assert lost["outcome"] == "NO_RESULT" and "resultAt" not in lost and lost["nextAt"] is None
        final = evaluate(db)["orders"]
        expired, = final["rows"]
        assert expired["issue"] == "ORDER_GAP" and expired["outcome"] == "EXPIRED"
        assert expired["nextAt"] == expired["resultAt"] == "10:45"
        assert "not for output" not in json.dumps(final)
        assert final["issued"] == 1 and db.total_changes == before


def test_missing_fresh_quote_is_not_a_missing_poll_and_does_not_prove_expiry(lab):
    with lab.db() as db:
        record(db, "14:00", signal("14:00"))
        start = at("14:10") + timedelta(seconds=3)
        minute_poll.start(db, start)
        minute_poll.stage(db, start, start, "EVALUATING", requested=1, received=1, current_quotes=0)
        row, = evaluate(db)["orders"]["rows"]
        assert row["issue"] == "ORDER_GAP" and row["outcome"] == "NO_RESULT"
        assert row["windows"][0]["reason"] == "NO_CURRENT"


def test_new_order_after_lunch_is_independent_even_with_the_same_parent_plan(lab):
    first = signal("11:25", planAt=at("10:15").isoformat())
    second = signal("13:05", planAt=first["planAt"])
    with lab.db() as db:
        record(db, "11:25", first)
        record(db, "11:30", orderWindowBlocks=["600001"])
        record(db, "13:05", dict(first, action="未成交", reason=EXPIRED_ORDER_REASON), second)
        record(db, "13:15", fill(second))
        morning = evaluate(db, "11:30", at("11:35"))
        assert morning["orders"]["outcomes"] == {"NO_RESULT": 1}
        assert morning["orders"]["issues"] == {"ORDER_NO_WINDOW": 1}
        assert any(f["code"] == "ORDER_NO_WINDOW" and f["ids"] == [1] for f in morning["findings"])
        orders = evaluate(db)["orders"]
        old, fresh = orders["rows"]
        assert old["windows"] == [] and old["resultAt"] == "13:05" and old["outcome"] == "EXPIRED"
        assert fresh["outcome"] == "FILLED" and fresh["issue"] is None and fresh["resultAt"] == "13:15"
        assert orders["blocked"] == 1 and orders["blocks"][0]["codes"] == ["600001"]


def test_explicit_plan_replacement_is_neither_expiry_nor_fill(lab):
    order = signal("14:40", planAt=at("10:15").isoformat())
    updated = signal("14:45", planAt=at("14:45").isoformat())
    with lab.db() as db:
        record(db, "14:40", order)
        record(db, "14:45", updated, previousPlan={"status": "已替换", "at": order["planAt"],
               "updated": updated["planAt"], "legs": {A.code: {}}})
        record(db, "14:50")
        record(db, "14:55", fill(updated))
        old, new = evaluate(db)["orders"]["rows"]
        assert old["outcome"] == "REPLACED" and old["resultAt"] == "14:45"
        assert new["outcome"] == "FILLED" and new["quantity"] == 200
        db.execute("UPDATE paper_point SET point=json_remove(point,'$.previousPlan')")
        old, new = evaluate(db)["orders"]["rows"]
        assert old["issue"] == "ORDER_NO_RESULT" and "resultAt" not in old


@pytest.mark.parametrize(("fixed", "result", "issue"), [
    (False, "14:10", None), (False, "14:15", None), (True, "14:15", None),
    (True, "14:10", "ORDER_INVALID_FILL"), (False, "14:20", "ORDER_INVALID_FILL"),
])
def test_both_exact_boundaries_and_fixed_entry_are_checked(lab, fixed, result, issue):
    event = signal(available=END.astimezone(UTC).isoformat())
    if fixed:
        event.update(entryAt=at("14:15").isoformat())
    with lab.db() as db:
        record(db, "14:05", event)
        record(db, result, fill(event, available=END.isoformat()))
        report = evaluate(db)
        row, = report["orders"]["rows"]
        assert [w["at"] for w in row["windows"]] == (["14:15"] if fixed else ["14:10", "14:15"])
        assert row["issue"] == issue
        assert any(f["code"] == "ORDER_INVALID_FILL" for f in report["findings"]) == bool(issue)


@pytest.mark.parametrize(("change", "expected"), [
    ("duplicate", "ORDER_CONFLICT"), ("plan", "ORDER_CONFLICT"), ("missing", "ORDER_UNVERIFIED"),
    ("price", "ORDER_UNVERIFIED"), ("wrong_side", "ORDER_NO_RESULT"), ("future", "ORDER_UNVERIFIED"),
])
def test_ambiguous_or_malformed_evidence_never_proves_a_fill(lab, change, expected):
    order = signal()
    result = fill(order)
    if change == "plan":
        result["planAt"] = at("10:15").isoformat()
    if change == "missing":
        del order["available"]
    if change == "price":
        result["price"] = -10
    if change == "wrong_side":
        result["side"] = "SELL"
    if change == "future":
        order["available"] = (AFTER + timedelta(days=1)).isoformat()
    with lab.db() as db:
        record(db, "10:30", order)
        record(db, "10:40", *([result, result] if change == "duplicate" else [result]))
        row, = evaluate(db)["orders"]["rows"]
        assert row["issue"] == expected and row["outcome"] != "FILLED"


def test_no_cross_day_or_shadow_join_and_prices_are_not_reconstructed(lab):
    order = signal()
    with lab.db() as db:
        record(db, "10:30", order, controlEvents=[order], ruleEvents=[order])
        record(db, "10:40", ruleEvents=[fill(order)])
        later = END + timedelta(days=3)
        db.execute("INSERT INTO paper_point VALUES(1,?,?)", (later.isoformat(), json.dumps(point(later, fill(order)))))
        report = evaluate(db, now=later + INTERVAL)
        row, = report["orders"]["rows"]
        assert row["outcome"] == "NO_RESULT" and "quantity" not in row


def test_pause_does_not_create_an_account_outage(lab):
    with lab.db() as db:
        record(db, "10:30", signal())
        db.execute("UPDATE paper_account SET lifecycle='PAUSED' WHERE id=1")
        db.execute("INSERT INTO paper_run_interval VALUES(1,?,?)", (at("09:30").isoformat(), at("10:36").isoformat()))
        row, = evaluate(db)["orders"]["rows"]
        assert row["windows"][0]["state"] == "INACTIVE"
        assert row["outcome"] == "INACTIVE" and row["issue"] is None


def test_saved_orders_are_frozen_and_old_history_only_gets_read_only_ledger_rows(lab):
    now = at("15:15")
    event = signal()
    with lab.db() as db:
        record(db, "10:30", event)
        record(db, "10:40", dict(event, action="未成交", reason="行情无成交量"))
    minute_watch.check(lab, lambda: now)
    with lab.db() as db:
        original = minute_watch.read(db, now)
        saved = original["report"]
        assert saved["orders"]["outcomes"] == {"UNFILLED": 1}
        assert not saved["orders"]["issues"] and saved["orders"]["source"] == "CHECKPOINT"
        db.execute("DELETE FROM paper_point WHERE id=1 AND at=?", (at("10:40").isoformat(),))
        assert minute_watch.read(db, now) == original
        saved.pop("orders")
        db.execute("UPDATE paper_minute_checkpoint SET report=? WHERE day=?",
                   (zlib.compress(json.dumps(saved).encode()), DAY))
        before = db.total_changes
        result = minute_watch.read(db, now)
        assert result["checks"] == original["checks"] and result["report"]["session"] == "HISTORY"
        orders = result["report"]["orders"]
        assert orders["source"] == "LEDGER" and orders["unreadablePoints"] == 1
        assert orders["outcomes"] == {"NO_RESULT": 1} and before == db.total_changes
