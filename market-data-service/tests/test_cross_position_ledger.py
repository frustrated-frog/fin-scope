import json
import sqlite3
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_position_ledger as ledger
from finscope_market_data.paper import cross_position_rebuild as rebuild

DAYS = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"]
CODE = "600001"
BUY = {"action": "成交", "price": 10.0, "fee": 5, "quantity": 100, "code": CODE, "side": "BUY", "at": DAYS[1]}
SELL = {**BUY, "side": "SELL", "price": 10.1, "fee": 6, "at": DAYS[2]}
PRICES = {DAYS[1]: {CODE: 10.5}}
DIVIDEND = {"ex_date": DAYS[2], "pay_date": DAYS[3], "dividend_per_share": 0.2, "per_share_bonus": 0.0}


def terms(events):
    return SimpleNamespace(rights={CODE: []}, actions=lambda *_: events)


def sample():
    main = {
        "fees": 11.0,
        "net": 0.0019,
        "staleMarks": 0,
        "unresolvedActionDays": 0,
        "missingRaw": 0,
        "fills": 2,
        "holdings": 0,
        "heldMarks": 1,
        "meanExposure": 1050 / 10045 / 4,
        "exposureDays": 4,
    }
    return {
        "capital": 10000,
        "curve": [[d, v, v] for d, v in zip(DAYS, [1, 1.0045, 1.0019, 1.0019], strict=True)],
        "orders": [BUY, SELL],
        "controlOrders": [BUY, SELL],
        "strategy": main,
        "control": main,
        "days": 4,
        "start": DAYS[0],
        "end": DAYS[-1],
        "indexCurve": dict.fromkeys(DAYS, 1),
        "benchmark": 0,
    }


def test_earned_cash_on_sale_then_payment_does_not_double_count(tmp_path):
    events = [[BUY], [SELL], []]
    s = sample()
    marks = rebuild.rebuild(s, events, terms([DIVIDEND]), PRICES)
    assert marks[DAYS[1]]["holdings"] == {CODE: 100}
    assert marks[DAYS[2]] == {
        "holdings": {},
        "positionValues": {},
        "earnedCash": {CODE: 20.0},
        "cash": 9999.0,
        "receivable": 20.0,
    }
    assert marks[DAYS[-1]]["receivable"] == 0 and marks[DAYS[-1]]["cash"] == 10019
    assert ledger.read(tmp_path, 9, "QUALITY", "holdout", s | {"positionLedger": marks}, events) == (marks, False)
    with pytest.raises(ValueError, match="缺少"):
        ledger.read(tmp_path, 9, "QUALITY", "development", s, events)


@pytest.mark.parametrize(
    "events,reason",
    [(None, "权益"), ([DIVIDEND | {"per_share_bonus": 0.1, "listing_date": DAYS[3]}], "送转股"), ([], "未核平")],
)
def test_unverified_entitlements_or_mismatched_income_stop_reconstruction(events, reason):
    with pytest.raises(ValueError, match=reason):
        rebuild.rebuild(sample(), [[BUY], [SELL], []], terms(events), PRICES)


def test_unsellable_shares_and_invalid_raw_marks_are_not_invented():
    with pytest.raises(ValueError, match="超过"):
        ledger.roll({}, [BUY, SELL])
    with pytest.raises(ValueError, match="超过"):
        ledger.roll({CODE: 100}, [SELL, SELL])
    with pytest.raises(ValueError, match="未复权"):
        rebuild.rebuild(sample(), [[BUY], [SELL], []], terms([]), {})
    assert ledger.roll({}, [{"action": "未成交"}]) == ({}, 0)
    assert ledger.roll({CODE: 200}, [SELL]) == ({CODE: 100}, 1004.0)


@pytest.mark.parametrize("problem", ["qty", "value", "date", "exposure", "cash", "false-income"])
def test_reconcile_shares_equity_cash_and_total_exposure(problem):
    s = sample()
    events = [[BUY], [SELL], []]
    marks = rebuild.rebuild(s, events, terms([DIVIDEND]), PRICES)
    day = marks[DAYS[1]]
    if problem == "qty":
        day["holdings"][CODE] = 200
    elif problem == "value":
        day["positionValues"][CODE] = 1060
    elif problem == "date":
        del marks[DAYS[0]]
    elif problem == "exposure":
        s["strategy"]["meanExposure"] = 0
    elif problem == "cash":
        day["cash"] -= 1
    elif problem == "false-income":
        day["earnedCash"][CODE] = 1
    with pytest.raises(ValueError):
        ledger.verify(s, events, marks)


def test_offline_rebuild_is_scoped_idempotent_and_bound_to_archived_fills(tmp_path, monkeypatch):
    req = {
        "direction": {"pool": "MARKET_DAILY"},
        "portfolioAware": True,
        "capital": 10000,
        "researchStart": DAYS[0],
        "researchDate": DAYS[-1],
    }
    s = sample()
    ex = {"development": s, "holdout": s | {"unresolved": ["待核"]}}
    raw = json.dumps({"studies": {"QUALITY": {"portfolioAware": True, "dailyExecution": ex}}})
    file = tmp_path / "paper-trading.db"
    with sqlite3.connect(file) as db:
        db.executescript("CREATE TABLE paper_job (id, request,state); CREATE TABLE paper_walk_result(job,result);")
        for i, r in enumerate((req, req | {"personalStudy": True}), 1):
            db.execute("INSERT INTO paper_job VALUES(?,?,'DONE')", (i, json.dumps(r)))
            db.execute("INSERT INTO paper_walk_result VALUES(?,?)", (i, raw))
    original = file.read_bytes()
    monkeypatch.setattr(rebuild, "TrialDailyTape", lambda *_: terms([DIVIDEND]))
    monkeypatch.setattr(rebuild, "quotes", lambda *_: PRICES)
    assert rebuild.supplement(tmp_path, 10) == {"created": 1, "verified": 0, "blocked": 1}
    assert rebuild.supplement(tmp_path, 10) == {"created": 0, "verified": 1, "blocked": 1}
    assert file.read_bytes() == original
    marks, offline = ledger.read(tmp_path, 1, "QUALITY", "development", s, [[BUY], [SELL], []])
    assert offline and marks[DAYS[-1]]["cash"] == 10019
    assert not ledger.archive_path(tmp_path, 1, "QUALITY", "development", s | {"orders": []}).exists()
    assert not ledger.archive_path(tmp_path, 2, "QUALITY", "development", s).exists()
