"""Review observable events, not hypothetical profit or revised order decisions."""
import json
from datetime import UTC, timedelta

import pytest
from test_minute_acceptance import AFTER, END, account, companion, report
from test_minute_freshness import STALE, A, B, bar

from finscope_market_data.paper import decision_inputs, minute_ledger
from finscope_market_data.paper.engine import INTERVAL
from finscope_market_data.paper.lab import PaperLab

SEEN = END + timedelta(seconds=30)
RESOLVED = END + 2 * INTERVAL


def order(action, **fields):
    return {"action": action, "code": A.code, "side": "BUY", "available": SEEN.isoformat(), **fields}


def point(at, *events):
    return {"at": at.isoformat(), "equity": 10000, "events": list(events)}


def test_archive_cross_checks_positions_and_resolution_only_on_the_same_account(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    account(lab, [A, B])
    old = (END - INTERVAL).isoformat()
    sources = {A.code: {"quality_status": STALE, "retrieved_at": SEEN.astimezone(UTC).isoformat()},
               B.code: {"quality_status": STALE, "as_of": old, "retrieved_at": SEEN.isoformat()}}
    raw = decision_inputs.encode({A.code: [bar()]}, [A.code, B.code], SEEN, SEEN, sources=sources)
    with lab.db() as db:
        companion(db, lab, END - INTERVAL)
        for version in (1, 91):
            missing = order("未成交", code=B.code, side="SELL", reason="该股票行情缺失")
            first = point(END, order("信号"), missing)
            first.update(holdings={B.code: version * 100}, positionValues={B.code: version * 1234.5})
            final = order("未成交", reason="可用资金不足一个交易单位") if version == 1 else order("成交", price=11, quantity=100, fee=5)
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (version, END.isoformat(), json.dumps(first)))
            db.execute("INSERT INTO paper_decision_input VALUES(?,?,?)", (version, END.isoformat(), raw))
            db.execute("INSERT INTO paper_point VALUES(?,?,?)",
                       (version, RESOLVED.isoformat(), json.dumps(point(RESOLVED, final))))
        _, earlier = report(db, SEEN)
        for check in earlier["checks"]:
            assert all("resolution" not in event for row in check["stocks"] for event in row["events"])
        _, slot = report(db)
        for check in slot["checks"]:
            rows = {row["code"]: row for row in check["stocks"]}
            assert rows[A.code]["used"] and not rows[B.code]["used"]
            assert rows[A.code]["reason"] == rows[B.code]["reason"] == STALE
            assert rows[A.code]["labelAt"] == END.isoformat() and rows[B.code]["labelAt"] == old
            assert rows[A.code]["receivedAt"] == SEEN.isoformat() and rows[A.code]["shares"] == 0
            assert rows[B.code]["shares"] == check["id"] * 100 and rows[B.code]["value"] == check["id"] * 1234.5
            assert rows[B.code]["events"] == [{"action": "未成交", "side": "SELL", "reason": "该股票行情缺失",
                                               "availableAt": SEEN.isoformat()}]
            match = rows[A.code]["events"][0]["resolution"]
            assert match["at"] == RESOLVED.isoformat()
            assert match["availableAt"] == rows[A.code]["events"][0]["availableAt"] == SEEN.isoformat()
            if check["id"] == 1:
                assert match["action"] == "未成交" and match["reason"] == "可用资金不足一个交易单位"
            else:
                assert match["action"] == "成交" and match["quantity"] == 100 and match["price"] == 11


@pytest.mark.parametrize("events", [
    [order("未成交", side="SELL")], [order("成交", code=B.code)], [order("未成交", available=None)],
    [order("未成交", available=(SEEN + timedelta(microseconds=1)).isoformat())],
    [order("成交"), order("未成交")], [order("成交", available="bad")],
])
def test_wrong_side_symbol_time_or_ambiguous_event_does_not_settle_a_signal(events):
    rows = minute_ledger.ledger([point(END, order("信号")), point(RESOLVED, *events)], AFTER)
    assert "resolution" not in rows[END.isoformat()]["events"][A.code][0]


def test_never_attach_a_future_day_or_impute_an_absent_valuation():
    tomorrow = RESOLVED + timedelta(days=1)
    records = [point(END, order("信号")), point(tomorrow, order("成交", price=11, quantity=100))]
    first = minute_ledger.ledger(records, tomorrow)[END.isoformat()]
    assert "resolution" not in first["events"][A.code][0]
    for reason in ("TIMEOUT", "FETCH_ERROR", "MISSING_WINDOW"):
        fields = {"failure": reason} if reason != "MISSING_WINDOW" else {}
        stock = minute_ledger.stock(first, B.code, fields, minute_ledger.missing_reason(fields), used=False)
        assert stock["reason"] == reason
        assert stock["shares"] is None and stock["value"] is None
        assert stock["labelAt"] is None and stock["receivedAt"] is None
