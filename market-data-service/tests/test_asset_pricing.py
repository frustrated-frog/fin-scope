from datetime import date, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from finscope_market_data.pricing_attribution import study
from finscope_market_data.pricing_factors import build, KEYS
from finscope_market_data.paper.asset_pricing import Query, asset_name
from finscope_market_data.risk_factors import SHANGHAI


def test_form_before_interval_and_freeze_legs_before_future_prices():
    keys = pd.Index(list("ABCDEF"))
    frame = pd.DataFrame({k:np.arange(1,7) for k in ["cap","pb","roe","relative_momentum_20","volatility_20"]},index=keys)
    seen = []
    def historical(members, day, at):
        seen.append((day,at))
        return frame, []
    members = {k:{"name":k,"code":k} for k in keys}
    prior, end = "2026-11-26", "2026-11-27"
    values = {k:{end:i*.01} for i,k in enumerate(keys)}
    values["X"]={end:.025}
    values["F"]={}
    panel = SimpleNamespace(dates=[end],aligned={end:prior},returns=values,benchmark="X",
        slices=[(datetime(2026,11,25,15,tzinfo=SHANGHAI),"2026-11-25",members),
                (datetime(2026,11,26,15,tzinfo=SHANGHAI),prior,{})],
        features=SimpleNamespace(frame=historical,dates={"2026-11-25":0},keys=keys,close=np.ones((1,6))))
    row = build(panel, .001)[0]
    assert seen == [("2026-11-25","2026-11-26T09:30:00")]
    assert row["values"]["market"] == pytest.approx(.024)
    assert row["legs"]["size"]["low"]["assigned"] == 2 and row["legs"]["size"]["low"]["n"] == 1
    assert row["values"]["size"] == pytest.approx(.005-.04)
    assert row["values"]["value"] == pytest.approx(row["values"]["size"])


def curve_and_subject():
    rng = np.random.default_rng(42)
    rows, subject = [], {}
    for i in range(50):
        day, prior = str(i+1).zfill(2), str(i).zfill(2)
        x = dict(zip(KEYS,rng.normal(0,.01,len(KEYS))))
        rows.append(dict(day=day,prior=prior,values=x))
        subject[day] = (prior, .0003 + 1.2*x["market"]-.4*x["value"])
    return rows, subject


def test_common_sample_nested_models_and_capital_linking():
    curve, subject = curve_and_subject()
    curve[23]["values"]["size"] = None
    out = study(curve, subject, "01", 0, 20)
    assert out["multi"]["n"] == out["market"]["n"] == 49
    assert out["multi"]["r2"] == pytest.approx(1) and out["multi"]["beta"]["market"] == pytest.approx(1.2)
    assert out["market"]["r2"] < out["multi"]["r2"]
    assert out["periods"]["latest"]["n"] == 26
    for p in out["periods"].values():
        assert sum(p["contributions"].values()) == pytest.approx(p["actual"])
    assert out["series"][23]["parts"] is None


def test_short_account_uses_only_prior_holdings_and_prior_factor_history():
    curve, stocks = curve_and_subject()
    acct = {d:(prior,.5*r) for d,(prior,r) in stocks.items() if d > "46"}
    prices = {"A":{d:r for d,(_,r) in stocks.items()}}
    weights = {prior:{"A":.5} for prior,_ in acct.values()}
    result = study(curve,acct,"47",0,20,weights,prices)
    assert result["multi"]["state"] == "INSUFFICIENT_DATA"
    first = result["series"][0]
    assert result["method"] == "HOLDINGS" and first["coverage"] == 1.
    assert first["holdingBeta"]["market"] == pytest.approx(.6)
    assert abs(first["parts"]["residual"]) < 1e-12
    prices["A"]["47"] = 10.
    assert study(curve,acct,"47",0,20,weights,prices)["series"][0]["parts"] == first["parts"]
    with pytest.raises(ValidationError):
        Query(start=date.today(),end=date.today(),asset="SZ:000001",account=1)


def test_index_and_equity_with_same_numeric_code_have_distinct_names():
    valuations = {"2026-11-27": {"000001": ("平安银行",)}}
    assert asset_name("SH:000001", valuations) == "上证指数"
    assert asset_name("SZ:000001", valuations) == "平安银行"


def test_published_factor_vintage_and_rf_adjustment(tmp_path):
    from finscope_market_data import factor_library
    row = dict(day="2026-11-26", prior="2026-11-25", formed="2026-11-24", values={"market":.01})
    factor_library.publish(tmp_path, [row], "2026-12-01T19:05")
    factor_library.publish(tmp_path, [{**row,"values":{"market":.06}}], "2026-12-01T19:04")
    panel = SimpleNamespace(dates=[row["day"]], slices=[])
    q = Query(start=row["day"],end=row["day"])
    assert factor_library.series(tmp_path,panel,q,.001)[0]["values"]["market"] == pytest.approx(.009)
    assert factor_library.read(tmp_path,q.start,q.end)[row["day"]]["values"]["market"] == .01


def test_coverage_queue_includes_former_members_and_skips_attempted(tmp_path):
    import sqlite3
    from contextlib import closing
    from finscope_market_data.research_archive import DB_NAME, SCHEMA
    from finscope_market_data.research_price_coverage import gaps
    with closing(sqlite3.connect(tmp_path/DB_NAME)) as db, db:
        db.executescript(SCHEMA)
        for d,c in [("2026-11-23","600001"),("2026-11-27","000001")]:
            db.execute("INSERT INTO valuation VALUES(?,?,?,1,1,1)",(d,c,c))
    store = SimpleNamespace(daily_bar_symbols=lambda: [])
    today = date(2026,11,27)
    assert gaps(tmp_path,store,today,today,2) == ["000001","600001"]
    with closing(sqlite3.connect(tmp_path/DB_NAME)) as db, db:
        db.execute("INSERT INTO price_backfill VALUES('000001',?)",(str(today),))
    assert gaps(tmp_path,store,today,today,2) == ["600001"]


async def test_concurrent_price_backfill_claims_only_fetch_once(tmp_path, monkeypatch):
    import asyncio
    import sqlite3
    from contextlib import closing
    from threading import get_ident
    from unittest.mock import AsyncMock

    from finscope_market_data import research_price_coverage as coverage
    from finscope_market_data.research_archive import DB_NAME

    with closing(sqlite3.connect(tmp_path / DB_NAME)) as db:
        db.execute("CREATE TABLE price_backfill(code TEXT PRIMARY KEY, attempted TEXT)")
    main = get_ident()
    claim = coverage._claim

    def checked(*args):
        assert get_ident() != main
        return claim(*args)

    monkeypatch.setattr(coverage, "_claim", checked)
    monkeypatch.setattr(coverage, "gaps", lambda *_: ["600001"])
    router = SimpleNamespace(snapshots=SimpleNamespace(daily_bar_count=lambda _: 420),
                             fetch=AsyncMock(return_value=SimpleNamespace(data=None)))
    day = date(2026, 11, 27)
    await asyncio.gather(*(coverage.batch(tmp_path, router, day, day) for _ in range(3)))
    router.fetch.assert_awaited_once()
    assert router.fetch.await_args.kwargs["minimum_history_count"] == 420
