from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import allocation_options, continuous_comparison as study
from finscope_market_data.paper.classic_recipe import Recipe
from finscope_market_data.paper.engine import COMMISSION_RATE, MIN_COMMISSION, new_book
from finscope_market_data.paper.lab import PaperLab


def test_enroll_paired_books_only_once_without_touching_source(tmp_path):
    lab = PaperLab(tmp_path / "test.db", lambda: None)
    recipe = Recipe(family="AI_TREND", period="1d").model_dump()
    spec = dict(capital=10000, pool="COHORT", source="冻结名单", codes=["600001"], origin="原策略",
                rule=dict(kind="python", name="原策略", hypothesis="短期延续", factor="趋势", code="def decide(ctx): pass",
                          recipe=recipe, sdkVersion=4, image="sha256:"+"0"*64, snapshot="1"*64))
    encoded = json.dumps(spec)
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(17,'source',?,?,?)",
                   (encoded, json.dumps({"classicSnapshots": ["1"*64], "curve": [{"at": "2026-11-27T15:00:00+08:00", "equity": 10000}]}), "2026-11-30"))
        lab.open_account(db, 17, lab.spec(db, 17))
        original = db.execute("SELECT book FROM paper_account WHERE id=17").fetchone()[0]
    study.enroll(lab)
    study.enroll(lab)
    catalog = lab.catalog()
    assert [row["id"] for row in catalog if row["hasBacktest"]] == [17]
    assert all(row["started"] for row in catalog)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 7
        assert db.execute("SELECT spec FROM paper_version WHERE id=17").fetchone()[0] == encoded
        assert db.execute("SELECT book FROM paper_account WHERE id=17").fetchone()[0] == original
        report = study.report(db, 17, "")
        assert report[0]["cashNet"] is None
        versions = [v["id"] for v in report[0]["accounts"]]
        for i, version in enumerate(versions):
            at = "2026-12-04T15:00:00+08:00"
            point = json.dumps(dict(equity=10000 - i*100, stale=[], events=[dict(action="成交", fee=5, price=10, quantity=100)]))
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (version, at, point))
        assert study.report(db, 17, "2026-12-03")[0]["dates"] == []
        observed = study.report(db, 17, "")[0]
        assert observed["dates"] == ["2026-12-04"]
        assert observed["accounts"][1]["net"] == pytest.approx(-.01)
        assert observed["accounts"][0]["fees"] == 5
        assert observed["accounts"][0]["minCommissionExtra"] == pytest.approx(MIN_COMMISSION - 1000 * COMMISSION_RATE)


def test_lot_mode_puts_the_same_negative_forecast_to_a_market_test(monkeypatch):
    at = datetime.fromisoformat("2026-12-03T14:45:00+08:00")
    monkeypatch.setattr(allocation_options, "risk_of", lambda w, *_: (w, {"annualVol": .1}))
    recipe = Recipe(family="AI_TREND", period="1d", holdings=3, exposure=.8, maxWeight=.4)
    book = new_book(10000)
    book["marks"] = {"600001": 10., "600002": 60.}
    bars = {c: [SimpleNamespace(observed_at=at, volume=100000, high=p+1, low=p-1)]
            for c, p in book["marks"].items()}
    signals = {c: dict(id=c, score=i+1, at=at.isoformat(), expires="2026-12-07T14:45:00+08:00",
                       formationPrice=p, expectedReturn=-.02) for i, (c, p) in enumerate(book["marks"].items())}
    ceilings = dict.fromkeys(bars, .3)
    options = allocation_options.build(book, ceilings, signals, bars, recipe, at, {})
    assert allocation_options.rule_choice(options)["key"] == "HOLD"
    choice = study.lot_choice(book, ceilings, signals, bars, recipe, at, {}, options[0])
    assert choice["shares"] == {"600001": 300}
    assert choice["net"] < 0
    assert choice["blocked"] is None
    assert book["cash"] == 10000 and not book["positions"]
