import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.paper import (
    cross_live,
    personal_jobs,
    personal_portfolio,
    personal_profile,
)
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.personal_profile import Profile

NOW = datetime.fromisoformat("2026-12-14T21:10:00+08:00")
OPEN = datetime.fromisoformat("2026-12-15T09:35:00+08:00")
DAY = str(NOW.date())


def funded():
    return dict(new_book(10000), personalProfile=Profile().model_dump(), profileRevision=1)


def plan(weights):
    book = funded()
    cross_live.freeze_weights(book, weights, DAY, OPEN.date(), NOW)
    return book


def test_blend_keeps_idle_budget_combines_overlap_and_spends_only_one_book():
    master = dict(funded(), members=[1, 3])
    a = plan({"601111": .3, "600001": .2})
    b = plan({"601111": .3, "000002": .3})
    sources = {1: a, 3: b}
    personal_portfolio.blend(master, sources, DAY, OPEN.date(), NOW)
    assert master["crossTargets"] == {"601111": .3, "600001": .1, "000002": .15}
    assert len(master["crossPlan"]["members"]) == 2
    bars = dict.fromkeys(master["crossTargets"], SimpleNamespace(open=10, high=10.5, low=9.5, volume=50000))
    point = cross_live.match_weight_open(master, bars, OPEN, OPEN, 10000)
    assert len(point["events"]) == 3 and point["holdings"]["601111"] == 300
    assert master["cash"] == pytest.approx(4982.5) and master["equity"] == 9982.5
    assert a["cash"] == b["cash"] == 10000 and not a["positions"] and not b["positions"]


def test_missing_stale_wrong_profile_and_retry_signals_never_instruct_a_sale():
    master = dict(funded(), members=[1, 2], crossTargets={"000001": .3})
    for bad in ({}, dict(plan({}), stale=["600001"]), dict(plan({}), profileRevision=8)):
        assert "等待" in personal_portfolio.blend(master, {1: plan({}), 2: bad}, DAY, OPEN.date(), NOW)
    for field, value in [("day", DAY), ("consumed", True), ("retryAttempt", True), ("remaining", {"000001": "SELL"})]:
        bad = plan({})
        bad["crossPlan"][field] = value
        assert "等待" in personal_portfolio.blend(master, {1: plan({}), 2: bad}, DAY, OPEN.date(), NOW)
    assert master["crossTargets"] == {"000001": .3} and "crossPlan" not in master
    with pytest.raises(ValueError, match="未授权"):
        personal_portfolio.blend(master, {1: plan({"300123": .2}), 2: plan({})}, DAY, OPEN.date(), NOW)
    held = dict(plan({"601111": .3}), crossReduceOnly=["601111"])
    personal_portfolio.blend(master, {1: held, 2: plan({})}, DAY, OPEN.date(), NOW)
    assert master["crossTargets"] == {}


def test_blend_cannot_select_control_or_reset_cash_and_frozen_plan(tmp_path, monkeypatch):
    lab = personal_jobs.isolated(PaperLab(tmp_path / "full.db", None))
    lab.index_store = SimpleNamespace(daily_history_as_of=lambda *_: [
        SimpleNamespace(close=3000, is_complete=True, trade_date=DAY)])
    with lab.db() as db:
        lab.jobs.schema(db)
        for i in (1, 2, 3):
            db.execute("INSERT INTO paper_version VALUES(?,?,?,?,?)", (i, str(i), '{"rule":{"kind":"python","crossCadence":"DAILY"}}', '{}', DAY))
            db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,?,?,?)",
                       (i, DAY, json.dumps(plan({"600001": .3})), "已冻结"))
            db.execute("INSERT INTO paper_simulation_tier VALUES(?,?,?,?,?)", (i, i, "VALUE", "CORE", i == 2))
    with pytest.raises(ValueError, match="主策略"):
        personal_portfolio.configure(lab, 1, [2], NOW)
    with pytest.raises(ValueError, match="不同"):
        personal_portfolio.configure(lab, 1, [1, 1], NOW)
    account = personal_portfolio.configure(lab, 1, [1, 3], NOW)
    monkeypatch.setattr(cross_live, "now", lambda: NOW)
    with lab.db() as db:
        def load():
            return db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id) WHERE id=?",
                              (account,)).fetchone()
        personal_portfolio.evening(lab, [load()], NOW)
        before = json.loads(load()["book"])
        assert before["crossTargets"] == {"600001": .3}
        db.execute("UPDATE paper_account SET book=json_set(book,'$.cash',8000) WHERE id=?", (account,))
    assert personal_portfolio.configure(lab, 1, [1], NOW) == account
    with lab.db() as db:
        personal_portfolio.evening(lab, [load()], NOW)
        after = json.loads(load()["book"])
        assert after["cash"] == 8000 and after["members"] == [1]
        assert after["crossPlan"] == before["crossPlan"]
    personal_profile.save(lab, 1, Profile(gem=True))
    with pytest.raises(ValueError, match="主策略"):
        personal_portfolio.configure(lab, 2, [1], NOW)


def test_desk_endpoint_separates_personal_mutations_and_rejects_bad_input(tmp_path):
    source = PaperLab(tmp_path / "general.db", None)
    app = FastAPI()
    app.include_router(source.routes())
    client = TestClient(app)
    path = "/v1/paper/versions/desk-studies"
    body = {"mode": "personalResearch", "version": 1}
    first = client.post(path, json=body)
    assert first.status_code == 200 and first.json()["profile"]["capital"] == 10000
    cmd = {"operation": "SAVE", "revision": 1, "settings": {"capital": 8000, "star": True}}
    assert client.post(path, json=dict(body, personal=cmd)).json() == {"revision": 2}
    assert client.post(path, json=dict(body, personal=cmd)).status_code == 422
    cmd["settings"]["capital"] = -1
    assert client.post(path, json=dict(body, personal=cmd)).status_code == 422
    assert client.post(path, json=body).json()["profile"]["capital"] == 8000
    assert not source.path.exists()


def test_blended_orders_never_roll_over_without_fresh_member_plans():
    book = dict(funded(), members=[1, 3])
    newer = plan({"600001": .3})
    newer["personalProfile"]["automatic"] = True
    sources = {1: plan({"600002": .3}), 3: newer}
    personal_portfolio.blend(book, sources, DAY, OPEN.date(), NOW)
    point = cross_live.match_weight_open(book, {}, OPEN, OPEN, 10000)
    assert len(point["events"]) == 2
    assert book["crossPlan"]["consumed"] and book["crossPlan"]["day"] == str(OPEN.date())
    assert book["crossPlan"]["members"][1]["id"] == 3
    single = sources[1]
    cross_live.match_weight_open(single, {}, OPEN, OPEN, 10000)
    assert single["crossPlan"]["retryAttempt"]


def test_close_scenario_counts_real_lots_costs_and_missing_quotes_without_touching_frozen_book(tmp_path, monkeypatch):
    from finscope_market_data.paper import personal_desk

    master = dict(funded(), members=[1, 3])
    sources = {1: plan({"600001": .3}), 3: plan({"600002": .3})}
    personal_portfolio.blend(master, sources, DAY, OPEN.date(), NOW)
    before = json.dumps(master)
    assert "盘后包" in personal_portfolio.preview(tmp_path, master)["reason"]
    assert "600002" in personal_portfolio.estimate(master, {"600001": 5.})["reason"]
    folder = tmp_path / "alpha-equity-packages"
    folder.mkdir()
    (folder / "20261214.zip").write_bytes(b"dated")
    records = [SimpleNamespace(symbol=SimpleNamespace(code=code), close=price, volume=100, amount=500)
               for code, price in [("600001", 5.), ("600002", 25.)]]
    monkeypatch.setattr(personal_portfolio.TdxDailyPackageService, "parse", lambda *_, **kw: records)
    result = personal_portfolio.preview(tmp_path, master)
    assert result["covered"] == 1 and result["fees"] == 5 and result["cash"] == 8494.25
    assert result["rows"]["600001"]["shares"] == 300
    blocked = result["rows"]["600002"]
    assert blocked["shares"] == 0 and blocked["budget"] == 1500 and blocked["oneLot"] == 2506.25
    assert "取整后为零" in blocked["reason"]
    assert json.dumps(master) == before
    lab = personal_jobs.isolated(PaperLab(tmp_path / "general.db", None))
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'p','{}','{}',?)", (DAY,))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(1,?,?,?)", (DAY, before, "冻结"))
    assert personal_desk.snapshot(lab)["accounts"][0]["preview"] == result
    personal_profile.save(lab, 1, Profile(capital=9000.))
    old = personal_desk.snapshot(lab)["accounts"][0]
    assert "preview" not in old and old["settings"]["capital"] == 10000
    master["crossPlan"]["consumed"] = True
    assert personal_portfolio.preview(tmp_path, master) is None
