from types import SimpleNamespace

import pytest

from finscope_market_data.paper.desk_replay import StudyQuery, execution, market, replay


def source():
    times = ["2026-10-08T" + clock + ":00+08:00" for clock in ("10:15","10:20","10:25","10:30","15:00")]
    bar = SimpleNamespace(open=10,high=10.2,low=9.9,close=10,volume=2000,amount=20000,estimated=False,actions=[])
    at = times[0]
    return dict(version=1, feeLimit=0, frames={t:{"A":bar} for t in times}, history=dict(
        decisions=[dict(at=at,targets={"A":1.})], plans=[dict(at=at,expires=times[-1],legs={})],
        trades=[dict(at=at,available=at.replace("15:00","15:03"),planAt=at,code="A",side="BUY",action="信号",maxShares=400)],
        universeTimeline=[dict(at=at,codes=["A"]),dict(at="2026-10-09T09:35",codes=["B"])]))


def test_sleeves_share_bar_liquidity_and_cash_reconciles():
    s = source()
    report = replay([s,dict(s,version=2)],[5000,5000],StudyQuery(mode="master",version=1))
    assert sum(r["filled"] for r in report["holdings"]) == 300
    assert report["equity"] == pytest.approx(sum(r["value"] for r in report["holdings"]) + sum(r["cash"] for r in report["sleeves"]))
    assert report["gross"] == pytest.approx(0.)
    assert report["net"] < 0.


def test_quantity_is_resized_from_weights_and_order_uses_next_eligible_open():
    s = source()
    q = StudyQuery(mode="capacity",version=1)
    small, big = [replay([s],[cash],q) for cash in (10000,100000)]
    assert big["holdings"][0]["requested"] == 10*small["holdings"][0]["requested"]
    assert big["completion"] < small["completion"]
    cases = execution(s,q)["cases"]
    assert all(c["path"][0]["at"][11:16]=="10:25" for c in cases)
    assert all(c["done"]<=300 and c["fees"]>0 for c in cases)


def test_historical_universe_respects_date_and_missing_return():
    s = source()
    result = market(s,StudyQuery(mode="market",version=1))
    assert [r["code"] for r in result["rows"]] == ["A"]
    assert result["rows"][0]["change"] is None
