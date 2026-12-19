import json
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_environment as env
from finscope_market_data.paper import cross_job
from finscope_market_data.paper import cross_regime_report as regimes
from finscope_market_data.paper.lab import PaperLab

BASE, FIRST, END = "2026-11-02", "2026-11-03", "2026-11-04"
NOW = datetime.fromisoformat("2026-11-05T15:30:00+08:00")


def sample():
    leg = {"fees": 5, "fills": 1, "staleMarks": 0, "unresolvedActionDays": 0, "missingRaw": 0}
    buy = {
        "action": "成交",
        "side": "BUY",
        "quantity": 100,
        "price": 10,
        "fee": 5,
        "at": FIRST + "T09:30:00+08:00",
    }
    return {
        "start": BASE,
        "end": END,
        "days": 3,
        "capital": 10000,
        "strategy": dict(leg, net=0.02),
        "control": dict(leg, net=-0.01),
        "curve": [[BASE, 1, 1], [FIRST, 1.03, 1.01], [END, 1.02, 0.99]],
        "benchmark": 0.01,
        "indexCurve": {BASE: 1, FIRST: 1, END: 1.01},
        "orders": [dict(buy, code="600001"), {"at": END, "action": "未成交", "reason": "涨停", "code": "600003"}],
        "controlOrders": [dict(buy, code="600002")],
    }


def archive(root, day, capture):
    dest = env.path(root, day)
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(
        json.dumps(
            {
                "version": env.VERSION,
                "day": day,
                "capturedAt": capture,
                "close": 3800,
                "covered": 250,
                "universe": 300,
                "sectors": {},
                "regime": "偏强",
                "index20": 0.06,
                "breadth": 0.6,
            }
        )
    )


def test_previous_close_only_unknown_days_still_sum_to_both_accounts(tmp_path):
    archive(tmp_path, BASE, BASE + "T18:00:00+08:00")
    archive(tmp_path, FIRST, "2026-11-06T15:00:00+08:00")
    archive(tmp_path, END, END + "T15:00:00+08:00")
    window = regimes.history({"development": sample()}, "development", 10000)
    result = regimes.analyze(tmp_path, window, NOW)
    a, b = result["rows"]
    assert (a["signal"], a["day"], a["trend"], a["reconstructed"]) == (BASE, FIRST, "上涨", False)
    assert a["changed"] and a["strategy"]["fees"] == 5 and a["gap"] == pytest.approx(0.02)
    assert b["trend"] == env.UNKNOWN and b["strategy"]["orders"][0]["reason"] == "涨停"
    assert not b["changed"] and b["gap"] == pytest.approx(0.01)
    assert result["total"]["withoutBest"] == pytest.approx(0.01)
    assert result["total"]["meanGap"] == pytest.approx(0.015)
    for groups in result["groups"].values():
        assert sum(g["days"] for g in groups) == 2
        assert sum(g.get("strategy", {}).get("fees", 0) for g in groups) == 5
        for key, value in {"main": 0.02, "peer": -0.01, "benchmark": 0.01, "gap": 0.03, "excess": 0.01}.items():
            assert sum(g.get(key, 0) for g in groups) == pytest.approx(value)
    later = regimes.analyze(tmp_path, window, datetime.fromisoformat("2026-11-06T19:00:00+08:00"))
    assert later["rows"][1]["reconstructed"] and later["total"] == result["total"]


def test_invalid_archive_is_unknown_instead_of_non_json_numbers(tmp_path):
    archive(tmp_path, BASE, BASE + "T18:00:00+08:00")
    file = env.path(tmp_path, BASE)
    file.write_text(json.dumps(json.loads(file.read_text()) | {"index20": float("nan")}))
    assert env.load(tmp_path, BASE, NOW) is None


def test_coverage_does_not_substitute_for_distinct_fills_or_an_opening(tmp_path):
    window = regimes.history({"holdout": sample()}, "holdout", 10000)
    row = regimes.analyze(tmp_path, window, NOW)["rows"][0]
    assert "不足" in regimes.summary([row] * 9, "震荡")["reason"]
    assert "reason" not in regimes.summary([row] * 10, "震荡")
    assert "无成交差异" in regimes.summary([dict(row, changed=False)] * 10, "震荡")["reason"]
    expired = dict(row, control=dict(row["control"], expired=1))
    assert "错过" in regimes.summary([expired] + [row] * 9, "震荡")["reason"]
    assert "资料" in regimes.summary([row] * 10, env.UNKNOWN)["reason"]


@pytest.mark.parametrize(
    "problem", ["gap", "missing", "stale", "start", "net", "fees", "count", "date", "index", "price"]
)
def test_inconsistent_ledgers_do_not_produce_attribution(tmp_path, problem):
    s = sample()
    execution = {"development": s}
    if problem == "gap":
        execution["unavailableDates"] = {FIRST: "行情缺口"}
    elif problem == "missing":
        del s["indexCurve"][FIRST]
    elif problem == "stale":
        s["strategy"]["staleMarks"] = 1
    elif problem == "start":
        s["curve"][0][1] = 1.1
    elif problem == "net":
        s["control"]["net"] = 0.05
    elif problem == "fees":
        s["control"]["fees"] = 7
    elif problem == "count":
        s["strategy"]["fills"] = 0
    elif problem == "date":
        s["curve"][1][0] = END
    elif problem == "index":
        s["benchmark"] = 0.4
    elif problem == "price":
        s["orders"][0]["price"] = 0
    with pytest.raises(ValueError):
        regimes.analyze(tmp_path, regimes.history(execution, "development", 10000), NOW)


def test_only_prior_comparable_development_groups_can_inform_new_hypotheses(tmp_path):
    days = [BASE]
    for _ in range(20):
        days.append(str(next_session(date.fromisoformat(days[-1]))))
    s = sample()
    s.update(
        days=len(days),
        end=days[-1],
        indexCurve=dict.fromkeys(days, 1),
        benchmark=0,
        curve=[[d, 1 + i / 1000, 1 - i / 2000] for i, d in enumerate(days)],
    )
    cutoff = datetime.fromisoformat(days[-1] + "T20:00:00+08:00")
    for i, day in enumerate(days[:-1]):
        archive(tmp_path, day, cutoff.isoformat())
        if i >= 10:
            file = env.path(tmp_path, day)
            file.write_text(json.dumps(json.loads(file.read_text()) | {"index20": 0.01}))
    for key, arm in (("orders", "strategy"), ("controlOrders", "control")):
        s[key] = [s[key][0], dict(s[key][0], at=days[11], side="SELL")]
        s[arm].update(fills=2, fees=10)

    def feedback(when, missing=()):
        return regimes.development_feedback(tmp_path, 9, s, 10000, when, missing)

    later = cutoff + timedelta(days=1)
    assert not feedback(cutoff) and not feedback(later, [FIRST])
    (row,) = feedback(later)
    assert row["end"] == days[-1] and row["source"] == "开发段环境复盘"
    assert "含事后补建" in row["detail"] and "20/20" in row["detail"]
    assert "上涨 10 日 +0.150" in row["detail"] and "震荡 10 日 +0.150" in row["detail"]
    archive(tmp_path, BASE, (later + timedelta(days=1)).isoformat())
    assert not feedback(later)


def test_desk_is_scoped_to_completed_full_market_study_and_selected_phase(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    job = cross_job.enqueue(lab.jobs, END)["jobId"]
    request = {"direction": {"pool": "MARKET_DAILY"}, "capital": 10000}
    study = {
        "portfolioAware": True,
        "dailyExecution": {"development": sample(), "holdout": {"hidden": "留出秘密"}},
    }
    with lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE',request=? WHERE id=?", (json.dumps(request), job))
        cross_job.save(db, job, {"studies": {"RESIDUAL": study}})
    app = FastAPI()
    app.include_router(lab.routes())
    url = "/v1/paper/versions/desk-studies"
    payload = {
        "mode": "alphaRegimes",
        "version": 1,
        "researchJob": job,
        "researchFamily": "RESIDUAL",
        "trialPhase": "development",
        "trialSource": "daily",
    }
    with TestClient(app) as client:
        response = client.post(url, json=payload)
        assert response.status_code == 200 and response.json()["total"]["days"] == 2
        assert "留出秘密" not in response.text
        incomplete = client.post(url, json=payload | {"trialPhase": "holdout"}).json()
        assert "不完整" in incomplete["reason"] and "rows" not in incomplete
        assert "留出秘密" not in str(incomplete)
        for update in (
            {"trialSource": "minute"},
            {"researchFamily": "OTHER"},
            {"researchJob": job + 1},
        ):
            assert client.post(url, json=payload | update).status_code == 422
        with lab.db() as db:
            study["dailyExecution"]["development"]["control"]["unresolvedActionDays"] = 6
            cross_job.save(db, job, {"studies": {"RESIDUAL": study}})
        missing = client.post(url, json=payload).json()
        assert "公司权益待核" in missing["reason"] and "0 / 6" in missing["reason"] and "total" not in missing
        with lab.db() as db:
            db.execute(
                "UPDATE paper_job SET request=? WHERE id=?", (json.dumps(request | {"personalStudy": True}), job)
            )
        assert client.post(url, json=payload).status_code == 422
