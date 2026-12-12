import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.paper.lab import PaperLab


def test_batch_monitor_keeps_sessions_independent_and_skips_full_reports(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None, name_lookup=lambda codes: {c: "股票" + c for c in codes})
    monkeypatch.setattr(lab, "execution_health", lambda db, i, a, now: {"date": "2026-12-11", "days": []})
    app = FastAPI()
    app.include_router(lab.routes())
    with lab.db() as db:
        for i in range(1, 5):
            spec = dict(capital=10000, rule={"crossCadence": "DAILY"} if i == 2 else {})
            db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}','now')", (i, str(i), json.dumps(spec)))
            db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,'2026-10-01','{}','ok')", (i,))
        for i in (1, 2):
            for n in range(1, 23):
                at = f"2026-11-{n:02}T15:00:00+08:00"
                point = dict(at=at, equity=10000 + n, benchmark=10000, events=[])
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, at, json.dumps(point)))
            at = "2026-12-11T14:45:00+08:00"
            events = [dict(action="成交", side="BUY", quantity=100, fee=5, code="600001", private="unused"),
                      dict(action="未成交", side="SELL", code="600002", reason="停牌")]
            point = dict(at=at, equity=10030, benchmark=10000, events=events, scores={"unused": 1},
                         orderWindowBlocks=["600003"], entryCashBlocks={"600004": {"minimum": 303, "budget": 42}})
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, at, json.dumps(point)))
        db.execute("INSERT INTO paper_point VALUES(4,'2026-11-01','{}')")
    client = TestClient(app)
    payload = dict(mode="accountMonitor", version=1, accountIds=[1, 2, 2, 3, 4, 999])
    result = client.post("/v1/paper/versions/desk-studies", json=payload)
    assert result.status_code == 200
    assert "unused" not in result.text
    data = result.json()
    assert set(data["accounts"]) == {"1", "2", "3"}
    assert data["stockNames"]["600004"] == "股票600004"
    assert data["codes"] == ["600001", "600002", "600003", "600004"]
    minute, daily, empty = data["accounts"].values()
    assert minute["daySummary"] == dict(at=at, equity=10030, pnl=8, fees=5, blocked=1, fills=1)
    assert minute["points"][0]["entryCashBlocks"]["600004"]["budget"] == 42
    assert minute["points"][0]["events"][1]["reason"] == "停牌"
    assert minute["executionHealth"] and daily["executionHealth"] is None
    assert len(minute["daily"]) == len(daily["daily"]) == 20
    assert minute["daily"][-1]["at"] == at and daily["daily"][-1]["equity"] == 10022
    assert empty["daySummary"] is None and not empty["points"]
    assert client.post("/v1/paper/versions/desk-studies", json=dict(payload, accountIds=[-1])).status_code == 422
