import sqlite3
from datetime import timedelta

import pytest
from test_momentum_selection import CODES, SPEC, setup_selection_database, tape
from test_momentum_trial import DAYS, START, at, insert

from finscope_market_data.paper import momentum_execution as audit
from finscope_market_data.paper import momentum_experiment as experiment
from finscope_market_data.paper import momentum_selection as selection
from finscope_market_data.paper.engine import ENGINE, RANKED_CASH_ENGINE, RANKED_ENGINE
from finscope_market_data.paper.momentum_execution import Gate

A, B, C, D, E = CODES


@pytest.mark.parametrize(
    "gate,change",
    [
        (Gate.HELD, {"held": {A: 100, B: 100}}),
        (Gate.PENDING, {"pending": {A: 100}}),
        (Gate.FULL, {"held": {C: 100, D: 100}, "cap": 1}),
        (Gate.RESERVED, {"held": {C: 100}, "pending": {B: 1}}),
        (Gate.PRIORITY, {"held": {B: 100}, "issued": 1, "cap": 0}),
        (Gate.WINDOW, {"window": False}),
        (Gate.LOT, {"cap": 1004.99}),
        (Gate.CASH, {"cash": 1000, "available": 1000}),
        (Gate.COMMITTED, {"available": 990}),
        (Gate.READY, {}),
    ],
)
def test_first_block_is_exclusive_and_threshold_includes_fees(gate, change):
    args = {
        "code": A,
        "held": {},
        "pending": {},
        "slots": 2,
        "issued": 0,
        "window": True,
        "minimum": 1005,
        "cap": 1005,
        "cash": 1900,
        "available": 1005,
    }
    assert audit._gate(**{**args, **change}) == gate


def frame(clock, engine, picks=(), events=(), held=None, prices=None):
    stamp = at(DAYS[0], clock)
    balances = {
        "at": stamp.isoformat(),
        "cash": 3000,
        "equity": 4000,
        "holdings": held or {},
        "events": events,
        "rankedEngine": engine,
    }
    return selection.Frame(
        stamp,
        stamp + timedelta(seconds=1),
        {},
        prices or {c: 10 for c in picks},
        dict.fromkeys(picks, 1),
        {"original": list(picks)},
        balances,
    )


def signal(code, clock="09:35", rank=1):
    ready = at(DAYS[0], clock) + timedelta(seconds=1)
    return {
        "code": code,
        "rank": rank,
        "budget": 2000,
        "side": "BUY",
        "action": "信号",
        "available": ready.isoformat(),
    }


def test_legacy_signal_is_not_proof_of_affordability_and_later_fill_cannot_change_it():
    order = signal(A)
    before = frame("09:35", ENGINE, [A, B], [order], held={C: 100}, prices={A: 25, B: 32})
    pending = frame("09:40", ENGINE, [A, B], held={C: 100})
    # A later open allows a fill that was unaffordable at the decision close.
    fill = {**order, "action": "成交", "quantity": 100, "price": 19, "fee": 5}
    after = frame("09:45", ENGINE, [A], [fill], held={C: 100, A: 100})
    first, second, third = audit.ledger([before, pending, after], 2).values()
    assert [r["gate"] for r in first["members"]] == [Gate.LOT, Gate.PRIORITY]
    assert [r["gate"] for r in second["members"]] == [Gate.PENDING, Gate.RESERVED]
    assert third["members"][0]["gate"] == Gate.HELD
    assert first["members"][0]["resolved"] == after.at.isoformat()
    stats = audit.counts(first["members"])
    assert stats["overCap"] == {Gate.LOT: 1, Gate.PRIORITY: 1}
    assert stats["outside"] == stats["submitted"] == stats["filled"] == 1
    assert stats["buyable"] == 0


@pytest.mark.parametrize("engine,issued", [(ENGINE, True), (RANKED_CASH_ENGINE, True), (RANKED_ENGINE, False)])
def test_time_check_respects_original_engine_and_does_not_resolve_unseen_orders(engine, issued):
    late = frame("15:00", engine, [A], [signal(A, "15:00")] if issued else [])
    decision = audit.ledger([late], 2)[late.at.isoformat()]
    assert decision["members"][0]["gate"] == Gate.WINDOW
    assert audit.counts(decision["members"])["pending"] == int(issued)


def test_expiry_and_new_signal_for_same_code_are_reconciled_by_availability():
    first = signal(A)
    missed = {**first, "action": "未成交", "reason": "超过有效窗口"}
    before = frame("09:35", RANKED_ENGINE, [A], [first])
    another = frame("09:50", RANKED_ENGINE, [A], [missed, signal(A, "09:50")])
    decisions = audit.ledger([before, another], 2)
    stats = audit.counts([row for d in decisions.values() for row in d["members"]])
    assert stats["buyable"] == stats["submitted"] == 2
    assert stats["buyableRejections"] == stats["rejections"] == {"超过有效窗口": 1}
    assert stats["filled"] == 0 and stats["pending"] == 1
    missed["available"] = another.ready.isoformat()
    with pytest.raises(ValueError, match="一一对应"):
        audit.ledger([before, another], 2)


def test_mismatched_budget_and_missing_orders_fail_closed():
    with pytest.raises(ValueError, match="预算"):
        audit.ledger([frame("09:35", RANKED_ENGINE, [A], [{**signal(A), "budget": 500}])], 2)
    with pytest.raises(ValueError, match="席位"):
        audit.ledger([frame("09:35", RANKED_ENGINE, [B])], 2)


def test_decomposition_uses_same_frames_weights_days_and_zero_fills_absent_reasons():
    decisions, matches = {}, []

    def add(day, clock, amounts):
        stamp = at(day, clock).isoformat()
        rows, quotes = [], []
        for c, (gate, bought, end) in zip(CODES, amounts):
            row = {"code": c, "gate": gate, "overCap": gate == Gate.LOT}
            if gate == Gate.READY:
                row.update(budget=2000)
            if bought:
                row.update(quantity=100, budget=2000)
            rows.append(row)
            quotes.append({"code": c, "quantity": row.get("quantity", 0), "open": 10, "close": end})
        decisions[stamp] = {"members": rows}
        matches.append({"at": stamp, "members": quotes, "pool": 0.03})

    add(DAYS[0], "09:35", [(Gate.READY, True, 10), (Gate.LOT, False, 12)])
    add(DAYS[0], "10:35", [(Gate.READY, True, 10), (Gate.READY, False, 12)])
    add(DAYS[1], "09:35", [(Gate.READY, True, 12), (Gate.PRIORITY, False, 10)])
    add(DAYS[2], "09:35", [(Gate.LOT, True, 15)])
    result = audit.decompose(matches, decisions)
    assert result["days"] == 2 and len(result["times"]) == 3
    assert result["omitted"] == [matches[-1]["at"]]
    assert result["high"] == pytest.approx(0.07)
    assert result["ready"] == pytest.approx(0.095)
    assert result["filled"] == pytest.approx(0.07)
    assert result["parts"] == pytest.approx({Gate.LOT: -0.025, Gate.PRIORITY: 0.05})
    assert "high" not in audit.decompose(matches[-1:], decisions)
    matches[0]["members"][0]["code"] = E
    with pytest.raises(ValueError, match="不符"):
        audit.decompose(matches, decisions)


def test_historical_matched_prices_reconcile_to_selection():
    history = selection.study(SPEC, tape(), START, DAYS[0], audit=True)
    result = audit.study(SPEC, tape(), START, DAYS[0], frozen=history)
    assert result["totals"]["filled"] == history["accounts"]["original"]["buyCount"]
    for key, group in result["horizons"].items():
        sample = history["horizons"][key]
        assert group["days"] == sample["buyDays"]
        assert group["high"] == pytest.approx(sample["average"]["matchedGap"])
        assert group["filled"] == pytest.approx(sample["average"]["buyGap"])
        assert sum(group["parts"].values()) == pytest.approx(group["ready"] - group["high"])
    history["horizons"]["bars6"]["matches"].clear()
    with pytest.raises(ValueError, match="样本"):
        audit.study(SPEC, tape(), START, DAYS[0], frozen=history)


def test_registration_is_read_only_checks_history_and_restarts_forward_from_cash(tmp_path, monkeypatch):
    db = setup_selection_database(tmp_path, monkeypatch)
    now = at(DAYS[-1], "18:00")
    assert "尚未登记" in audit.report(db, 37, None, now, forward=False)["reason"]
    saved = experiment.register(db, selection=True)
    frozen = experiment.path(db, selection=True).read_bytes()
    before = db.read_bytes()
    history = audit.report(db, 37, None, now, forward=False)
    assert history["fingerprint"] == saved["digest"]
    assert "尚未登记" in audit.report(db, 37, DAYS[0], now, forward=False)["reason"]
    assert "等待" in audit.report(db, 37, None, now, forward=True)["reason"]
    with pytest.raises(ValueError, match="账户编号"):
        audit.report(db, 1, None, now, forward=False)
    assert db.read_bytes() == before
    future = saved["result"]["schedule"]
    rows = tape(future[:3], saved["result"]["lastAt"])
    with sqlite3.connect(db) as conn:
        insert(conn, rows)
    now = at(future[2], "14:59")
    period = audit.report(db, 37, None, now, forward=True)
    assert period["end"] == future[1] and period["first"] == future[0]
    assert not period["horizons"]["secondClose"]["times"]
    assert period["totals"]["filled"] == 2
    assert audit.report(db, 37, future[0], now, forward=True)["end"] == future[0]
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM paper_decision_input WHERE at=?", (rows[0][0],))
        conn.execute("UPDATE paper_point SET point='{}' WHERE at=?", (tape()[0][0],))
    with pytest.raises(ValueError, match="缺少决策输入"):
        audit.report(db, 37, None, now, forward=True)
    with pytest.raises(ValueError, match="输入已变更"):
        audit.report(db, 37, None, now, forward=False)
    assert experiment.path(db, selection=True).read_bytes() == frozen
