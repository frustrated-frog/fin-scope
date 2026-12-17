import json
from copy import deepcopy
from datetime import datetime

import pytest

from finscope_market_data.paper import (
    cross_contributions,
    cross_pnl,
    cross_protocol,
    cross_revision,
)
from finscope_market_data.paper.lab import PaperLab

DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]


def sample():
    dates = DAYS
    path = [[dates[0], 95, 200], [dates[1], 69, 100], [dates[2], 84, 0]]
    trade = {
        "code": "600001",
        "start": dates[0],
        "end": dates[2],
        "net": 84,
        "fees": 16,
        "fills": 3,
        "commission": 15,
        "tax": 1,
        "slippage": 1,
        "path": path,
        "entryChange": [None, 0.1, 0.2, 0.3],
        "afterExit": [0.4, -0.01, None],
    }
    reopened = {
        "code": "600001",
        "start": dates[-1],
        "net": -15,
        "fees": 5,
        "fills": 1,
        "commission": 5,
        "tax": 0,
        "path": [[dates[-1], -15, 100]],
        "entryChange": [None, 0.9, None, None],
    }
    report = {
        "trades": [trade, reopened],
        "closedNet": 84,
        "closed": 1,
        "openNet": -15,
        "openPositions": 1,
        "unallocated": 0,
    }
    orders = [
        {"at": dates[i] + "T09:35:00", "code": "600001", "action": "成交", "side": side, "fee": fee}
        for i, side, fee in [(0, "BUY", 5), (1, "SELL", 6), (2, "SELL", 5), (5, "BUY", 5)]
    ]
    orders.append({"at": dates[2], "code": "000002", "action": "未成交"})
    return {
        "capital": 10000,
        "days": 6,
        "start": dates[0],
        "end": dates[-1],
        "curve": [[d, 1 + v / 10000, 1.0] for d, v in zip(dates, [95, 69, 84, 84, 84, 69])],
        "strategy": {"fees": 21, "net": 0.0069, "fills": 4},
        "control": {"fees": 0, "net": 0, "fills": 0},
        "orders": orders,
        "controlOrders": [],
        "tradeReview": report,
        "controlReview": {
            "trades": [],
            "unallocated": 0,
            "closed": 0,
            "openPositions": 0,
            "closedNet": 0,
            "openNet": 0,
        },
    }


def test_reentry_partial_sale_and_actual_fees_reconcile_without_double_counting_open_pnl():
    data = sample()
    frozen = deepcopy(data)
    result = cross_pnl.historical(data)
    assert result["difference"] == {"entry": 90, "holding": -20, "exit": 20, "cost": -21, "net": 69}
    assert result["strategy"]["entryNext"] == {"count": 1, "mean": 0.1}
    assert result["strategy"]["exitThree"] == {"count": 1, "mean": -0.01}
    assert result["strategy"]["openNet"] == -15 and result["strategy"]["slippage"] is None
    assert result["strategy"]["commission"] == 20 and result["strategy"]["tax"] == 1
    assert result["focus"] == {"stage": "税费", "amount": -21, "drivers": [{"code": "600001", "amount": -21}]}
    assert data == frozen


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s["curve"][2].__setitem__(1, 1.0083),
        lambda s: s["strategy"].update(fees=20),
        lambda s: s["strategy"].update(staleMarks=1),
        lambda s: s["tradeReview"].update(unallocated=0.01),
        lambda s: s["tradeReview"].update(openNet=-14),
        lambda s: s["tradeReview"]["trades"][0].update(fills=2),
        lambda s: s["tradeReview"]["trades"][0]["path"].pop(1),
        lambda s: s["tradeReview"]["trades"][0].update(tax=2),
        lambda s: s["orders"][0].update(code="600002"),
        lambda s: s["orders"][2].update(side="BUY"),
        lambda s: s["orders"][2].update(fee=float("nan")),
        lambda s: s["tradeReview"].pop("trades"),
        lambda s: s.update(unresolved=["unknown"]),
        lambda s: s["curve"][1].__setitem__(0, DAYS[2]),
    ],
)
def test_missing_inputs_or_ledger_drift_are_not_attributed(change):
    data = sample()
    change(data)
    assert set(cross_pnl.historical(data)) == {"reason"}


def test_largest_stock_differences_and_other_amounts_reconcile_even_for_control_only_stocks():
    data = sample()
    for index in range(7):
        code = f"00000{index}"
        data["controlReview"]["trades"].append(
            {
                "code": code,
                "start": DAYS[-1],
                "fees": 5,
                "fills": 1,
                "net": index - 5,
                "path": [[DAYS[-1], index - 5, 100]],
            }
        )
        data["controlOrders"].append({"code": code, "fee": 5, "at": DAYS[-1], "action": "成交", "side": "BUY"})
    data["controlReview"].update(openPositions=7, openNet=-14)
    data["control"].update(net=-0.0014, fills=7, fees=35)
    data["curve"][-1][2] = 0.9986
    result = cross_pnl.historical(data)
    assert result["remaining"] == 3 and result["stocks"][1]["code"] == "000000"
    assert result["difference"]["net"] == 83 and result["difference"]["cost"] == 14
    for key in cross_pnl.FIELDS:
        assert sum(r[key] for r in result["stocks"]) + result["other"][key] == result["difference"][key]


def test_paired_forward_drops_pending_orders_and_retains_only_settled_dividend_income(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", None)
    versions = [{"id": i, "control": i == 2, "capital": 10000} for i in [1, 2]]
    with lab.db() as db:
        for i in (1, 2):
            db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}','2026-11-30')", (i, str(i), "{}"))
            for n, day in enumerate(DAYS[:3]):
                active = i == 1
                at = day + ("T15:00:00+08:00" if n < 2 else "T09:35:00+08:00")
                event = {"code": "A", "side": "BUY", "action": "成交", "quantity": 100, "fee": 5, "price": 10}
                point = {
                    "at": at,
                    "holdings": {"A": 100} if active else {},
                    "positionValues": {"A": 1000} if active else {},
                    "equity": [9995, 10005, 10000][n] if active else 10000,
                    "events": [event] if active and n != 1 else [],
                    "receivable": 10 if active and n else 0,
                    "earnedCash": {"A": 10} if active and n == 1 else {},
                }
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, at, json.dumps(point)))
        live = cross_contributions.forward(db, versions, attribution=True)["pnlAttribution"]
        assert live["end"] == DAYS[1] and live["difference"]["net"] == 5
        assert live["difference"]["holding"] == 10 and live["strategy"]["cost"] == -5
        assert live["strategy"]["exitThree"]["count"] == 0
        first = cross_contributions.forward(db, versions, DAYS[0] + "T15:00:00+08:00", attribution=True)
        assert first["pnlAttribution"]["difference"]["net"] == -5


def test_review_reads_both_phases_but_verified_replay_supplies_only_development_to_next_revision(tmp_path):
    data = sample()
    study = {
        "family": "QUALITY",
        "name": "收益复核",
        "hypothesis": "入场时点差异",
        "falsifier": "扣费后落后",
        "adaptation": "只改持有期",
        "controlDescription": "原主策略",
        "portfolioAware": True,
        "validation": {"revision": {"comparison": {"development": {"changed": 3}, "holdout": {"private": True}}}},
        "development": {},
        "holdout": {},
        "execution": {"development": data, "holdout": deepcopy(data)},
    }
    for phase in study["execution"].values():
        phase.update(benchmark=0.02)
    study["execution"]["holdout"]["tradeReview"]["trades"][0]["entryChange"][1] = 0.12345678

    def review(schema, prompt):
        assert "pnlAttribution" in prompt and ".12345678" in prompt and "600001" in prompt
        assert '"path"' not in prompt
        return schema(decisions=[{"family": "QUALITY", "observe": False, "reason": "等待独立验证"}])

    cross_protocol.review_batch(review, {"QUALITY": study})
    lab = PaperLab(tmp_path / "paper.db", None)
    with lab.db() as db:
        lab.jobs.schema(db)
        raw = json.dumps({"dynamicParent": {"job": 1}, "replayOf": 2})
        db.execute(
            "INSERT INTO paper_job(id,state,request,created,auto_key) VALUES(3,'DONE',?,'2026-12-09','verified-replay:2:abc')",
            (raw,),
        )
        db.execute("INSERT INTO paper_walk_result VALUES(3,?)", (json.dumps({"studies": {"QUALITY": study}}),))
        assert cross_revision.previous(db, 1, datetime(2026, 12, 8)) == ([], [])
        history, attempts = cross_revision.previous(db, 1, datetime(2026, 12, 10))
        assert not history and attempts[0]["pnlAttribution"]["strategy"]["entryNext"]["mean"] == 0.1
        assert "12345678" not in str(attempts) and "holdout" not in str(attempts)
