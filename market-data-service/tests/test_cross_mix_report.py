import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.paper import cross_job
from finscope_market_data.paper.lab import PaperLab

BASE, END = "2026-11-02", "2026-11-03"
URL = "/v1/paper/versions/desk-studies"


def saved(code):
    main = {
        "net": 0.0095,
        "fees": 5,
        "fills": 1,
        "missingRaw": 0,
        "staleMarks": 0,
        "unresolvedActionDays": 0,
        "exposureDays": 2,
        "holdings": 1,
        "heldMarks": 1,
        "meanExposure": 1100 / 10095 / 2,
    }
    trade = {"action": "成交", "code": code, "at": END, "price": 10, "side": "BUY", "quantity": 100, "fee": 5}
    close = {
        "cash": 8995,
        "receivable": 0,
        "holdings": {code: 100},
        "positionValues": {code: 1100},
        "earnedCash": {},
    }
    cash = {"cash": 10000, "receivable": 0, "holdings": {}, "positionValues": {}, "earnedCash": {}}
    return {
        "capital": 10000,
        "start": BASE,
        "end": END,
        "days": 2,
        "curve": [[BASE, 1, 1], [END, 1.0095, 1.0095]],
        "benchmark": 0.01,
        "indexCurve": {BASE: 1, END: 1.01},
        "strategy": main,
        "control": main,
        "orders": [trade],
        "controlOrders": [trade],
        "positionLedger": {BASE: cash, END: close},
    }


@pytest.fixture
def reports(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    app = FastAPI()
    app.include_router(lab.routes())
    jobs = []
    for label in ("own", "other", "late", "pending", "private", "minute", "stale"):
        key = lab.jobs.submit({"crossSection": True, "researchDate": END}, "test-mix-" + label)["jobId"]
        jobs.append(key)
        request = {"portfolioAware": True, "direction": {"pool": "MARKET_DAILY"}, "capital": 10000}
        if label == "private":
            request["personalStudy"] = True
        sample = saved(f"{600000 + key}")
        if label == "stale":
            sample["strategy"]["staleMarks"] = 1
        study = {
            "name": label,
            "family": "QUALITY",
            "portfolioAware": True,
            "selection": {"mode": "MARKET_DAILY"},
            "versions": [],
        }
        study["execution" if label == "minute" else "dailyExecution"] = {
            "development": sample,
            "holdout": {"hidden": "留出段不能自动带入"},
        }
        with lab.db() as db:
            db.execute(
                "UPDATE paper_job SET state=?, request=? WHERE id=?",
                ("RUNNING" if label == "pending" else "DONE", json.dumps(request), key),
            )
            cross_job.save(db, key, {"studies": {"QUALITY": study}})
    payload = {
        "mode": "alphaMix",
        "version": 1,
        "researchJob": jobs[0],
        "researchFamily": "QUALITY",
        "trialPhase": "development",
        "trialSource": "daily",
    }
    with TestClient(app) as client:
        yield client, payload, jobs


def test_desk_only_returns_same_phase_and_source_with_requested_stock_detail(reports):
    client, payload, keys = reports
    first = client.post(URL, json=payload)
    assert first.status_code == 200 and "留出段不能自动带入" not in first.text
    data = first.json()
    assert data["selected"]["job"] == keys[1]
    assert [m["partner"]["job"] for m in data["matches"]] == keys[1:3]
    assert "估值陈旧" in data["blocked"][0]["reason"] and data["blocked"][0]["partner"]["job"] == keys[-1]
    assert data["matches"][0]["combined"]["pnl"] == 190
    assert "rows" not in data["matches"][0]
    query = payload | {"second": keys[2], "partnerFamily": "QUALITY"}
    chosen = client.post(URL, json=query).json()
    assert chosen["selected"]["job"] == keys[2]
    assert [s["code"] for s in chosen["rows"][0]["stocks"]] == [str(600000 + i) for i in (keys[0], keys[2])]
    assert chosen == client.post(URL, json=query).json()
    assert "positionLedger" not in first.text and "indexCurve" not in first.text


def test_registered_grid_defaults_to_prospective_window_and_rejects_unknown_modes(reports):
    client, _, _ = reports
    query = {"mode": "alphaMixCohort", "version": 1}
    result = client.post(URL, json=query).json()
    assert result["window"] == "registered" and "尚未登记" in result["reason"]
    assert client.post(URL, json=query | {"cohortWindow": "prior"}).json()["window"] == "prior"
    assert client.post(URL, json=query | {"cohortWindow": "all"}).status_code == 422


def test_explicit_cross_phase_review_never_blends_execution_methods(reports):
    client, payload, keys = reports
    query = payload | {"mode": "alphaMixCheck", "second": keys[1], "partnerFamily": "QUALITY"}
    result = client.post(URL, json=query).json()
    assert result["development"]["combined"]["pnl"] == 190
    assert "rows" not in result["development"]
    for phase in ("holdout", "forward", "observation"):
        assert "reason" in result[phase] and "combined" not in result[phase]
    mixed = client.post(URL, json=query | {"second": keys[5]}).json()
    assert "口径不同" in mixed["development"]["reason"]
    for bad in (keys[0], keys[3], keys[4], None):
        assert client.post(URL, json=query | {"second": bad}).status_code == 422


def test_wrong_or_unavailable_pair_never_switches_to_another_ledger(reports):
    client, payload, keys = reports
    for change in (
        {"researchJob": keys[4]},
        {"researchJob": keys[3]},
        {"researchFamily": "OTHER"},
        {"trialSource": "minute"},
        {"second": keys[1]},
        {"second": keys[0], "partnerFamily": "QUALITY"},
    ):
        assert client.post(URL, json=payload | change).status_code == 422
    for change in (
        {"second": keys[-1], "partnerFamily": "QUALITY"},
        {"second": keys[1], "partnerFamily": "OTHER"},
        {"trialPhase": "holdout"},
        {"researchJob": keys[-1]},
        {"second": keys[4], "partnerFamily": "QUALITY"},
    ):
        result = client.post(URL, json=payload | change).json()
        assert result.get("reason") and "rows" not in result and "selected" not in result
