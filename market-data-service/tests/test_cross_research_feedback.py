import json
from datetime import datetime

import pytest

from finscope_market_data.paper import cross_research_feedback as feedback
from finscope_market_data.paper.lab import PaperLab

CUTOFF = datetime.fromisoformat("2026-12-18T15:00:00+08:00")


def sample():
    metrics = {
        "net": -0.01,
        "fees": 5,
        "fills": 1,
        "staleMarks": 0,
        "unresolvedActionDays": 0,
        "missingRaw": 0,
    }
    trade = {"action": "成交", "side": "BUY", "code": "A"}
    return {
        "start": "2026-09-01",
        "end": "2026-10-30",
        "capital": 10000,
        "days": 32,
        "strategy": metrics,
        "control": dict(metrics, net=-0.02, fees=15, fills=3),
        "orders": [trade, dict(trade, code="B", action="未成交")],
        "controlOrders": [trade, dict(trade, code="B"), dict(trade, code="C")],
        "contributions": {
            "residual": 0,
            "stocks": [
                {"code": "A", "shared": 0, "onlyStrategy": 0, "onlyControl": -30},
                {"code": "B", "shared": 0, "onlyStrategy": 0, "onlyControl": -50},
                {"code": "C", "shared": 0, "onlyStrategy": 0, "onlyControl": 80},
            ],
        },
    }


def test_opportunity_preserves_loss_sign_and_requires_exclusive_buys_in_full_window():
    data = sample()
    pnl, exclusive = feedback.development(63, data, 10000, CUTOFF)
    assert "-100.00 / -200.00" in pnl["detail"] and "相差 +100.00" in pnl["detail"]
    assert "5.00 / 15.00" in pnl["detail"] and "1 / 3 笔" in pnl["detail"]
    assert "2 只" in exclusive["detail"] and "-30.00 元" in exclusive["detail"]
    assert "B +50.00 元、C -80.00 元" in exclusive["detail"]
    data["contributions"]["stocks"].pop()
    assert feedback.opportunities(data) is None
    data["controlOrders"].pop()
    assert feedback.opportunities(data) is None


@pytest.mark.parametrize(
    "key", ["unresolvedActionDays", "missingRaw", "staleMarks", "fees", "net"]
)
def test_rejects_unsettled_inputs_or_inconsistent_time_and_funding(key):
    data = sample()
    assert not feedback.development(1, data, 5000, CUTOFF)
    assert not feedback.development(1, data, 10000, CUTOFF.replace(month=10))
    data["control"][key] = None
    assert not feedback.development(1, data, 10000, CUTOFF)


def test_retrospective_projection_has_no_holdout_or_invented_test_and_scopes_missing_dates():
    data = sample()
    execution = {"development": data, "holdout": {"private": "HIDDEN"}, "unavailableDates": {"2026-11-01": "x"}}
    study = {"dailyExecution": execution}
    rows = feedback.desk_observations(4, study, 10000, CUTOFF)
    assert len(rows) == 2 and "HIDDEN" not in str(rows) and "revisionTest" not in study
    execution["unavailableDates"]["2026-10-01"] = "x"
    assert not feedback.desk_observations(4, study, 10000, CUTOFF)
    study["revisionEffect"] = {"development": {"fillDays": 0, "checked": 0, "missing": 77}}
    row, = feedback.desk_observations(4, study, 10000, CUTOFF)
    assert "不能评价" in row["detail"]


def test_no_comparison_from_incomplete_forward_and_execution_issue_is_explicit():
    total = sample()
    for key in feedback.SIDES:
        total[key].update(expired=1, pnl=-5)
    total.update(fillDays=0)
    assert not feedback.forward(3, {"total": total, "verdict": "INCOMPLETE"})
    (row,) = feedback.forward(3, {"total": total, "verdict": "WATCH"})
    assert row["source"] == "配对模拟" and "错过窗口共 2 条" in row["detail"]
    assert "不能据此推断" in row["detail"]


def test_projection_cannot_reintroduce_reviews_or_nested_old_holdout_and_deduplicates():
    dev = {"checked": 0, "missing": 77, "hits": 0, "fillDays": 0, "reason": "缺少输入"}
    entry = {
        "job": 63,
        "managed": True,
        "pool": "MARKET_DAILY",
        "review": "HIDDEN",
        "tierReasons": ["HIDDEN"],
        "source": {"idea": {"performance": {"holdout": "HIDDEN"}}},
        "performance": {"holdout": "HIDDEN", "development": {"note": "没有完整行情"}},
        "priorDevelopment": [
            {
                "job": 66,
                "parent": 63,
                "through": "2026-12-01",
                "name": "相对退出",
                "development": dev,
            }
        ],
    }
    frozen = feedback.material(entry)
    assert feedback.material(frozen) == frozen and "HIDDEN" not in str(frozen)
    assert (
        "没有完整行情" not in str(frozen)
        and "缺数 77 次" in frozen["observations"][0]["detail"]
    )
    assert frozen["observations"][0]["job"] == 66
    assert "不能评价规则" in frozen["observations"][0]["detail"]
    assert entry["performance"]["holdout"] == "HIDDEN" and "observations" not in entry


def test_recent_separates_failed_jobs_rejects_late_or_private_records_and_ignores_holdout(
    tmp_path,
):
    lab = PaperLab(tmp_path / "paper.db", None)
    payload = {
        "studies": {
            "TEST": {
                "name": "测试",
                "review": "HIDDEN",
                "dailyExecution": {"development": sample(), "holdout": "HIDDEN"},
            }
        }
    }
    with lab.db() as db:
        lab.jobs.schema(db)
        for job, state in enumerate(("DONE", "FAILED", "DONE", "DONE"), 1):
            request = {"dailyPython": True, "researchDate": "2026-12-15"}
            if job == 3:
                request["personalStudy"] = True
            day = CUTOFF.isoformat() if job == 4 else "2026-12-17"
            db.execute(
                "INSERT INTO paper_job(id,state,created,request,log) VALUES(?,?,?,?,?)",
                (job, state, day, json.dumps(request), '["HIDDEN"]'),
            )
            db.execute(
                "INSERT INTO paper_walk_result VALUES(?,?)", (job, json.dumps(payload))
            )
        rows = feedback.recent(db, CUTOFF)
        assert [r["job"] for r in rows] == [2, 1] and "HIDDEN" not in str(rows)
        assert "执行失败" in rows[0]["reason"] and "strategy" not in rows[0]
        assert rows[1]["strategy"]["net"] == -0.01
