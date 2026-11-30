from datetime import datetime, timedelta
import json
import sqlite3
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import execution_quality as quality
from finscope_market_data.paper.engine import SHANGHAI

AT = datetime(2026, 11, 25, 14, 45, tzinfo=SHANGHAI)
TOMORROW = AT + timedelta(days=1)
CODE = "600001"


def plan(at, target):
    return dict(at=at.isoformat(), expires=TOMORROW.isoformat(), status="进行中",
                legs={CODE:dict(target=target,reason="按剩余股数提交委托")})


def tick(book, at, price, shares, fills=(), source="ai"):
    ts = at.isoformat()
    history = {CODE:[SimpleNamespace(observed_at=at,close=price,volume=5000)]} if price is not None else {}
    p = dict(at=ts, holdings={CODE:shares},events=list(fills))
    return dict(at=ts,executionQualityEvents=quality.capture(book,p,history,source))


def fill(side, price, opening, tax=0., qty=100):
    return dict(planAt=AT.isoformat(),code=CODE,side=side,action="成交",quantity=qty,price=price,
                executionOpen=opening,commission=5.,stampTax=tax,fee=5.+tax,available=AT.isoformat())


def read(points, indices):
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE paper_point (id,at,point)")
        db.executemany("INSERT INTO paper_point VALUES (17,?,?)",[(p["at"],json.dumps(p)) for p in points])
        return quality.report(db,17,[points[i] for i in indices],SimpleNamespace(rebalance="DAILY"))


@pytest.mark.parametrize(("side","before","target","px","opening","terminal","tax","expected"),
                         [("BUY",0,300,10.02,10.01,10.05,0.,17.),
                          ("SELL",300,0,10.02,10.01,10.05,.5,-6.5)])
def test_signed_partial_shortfall_and_asof_lesson(side,before,target,px,opening,terminal,tax,expected):
    book = dict(rebalancePlan=plan(AT,target))
    issued = tick(book,AT,10,before)
    held = 100 if side == "BUY" else 200
    partial = tick(book,AT+timedelta(minutes=10),10.03,held,[fill(side,px,opening,tax)])
    book["rebalancePlan"]["status"] = "已到期"
    end = tick(book,TOMORROW,terminal,held)
    rows = [issued,partial,end]
    d = read(rows,[0,1])
    v = d["cases"][0]["ai"]
    assert v["total"] == expected and v["completion"] == 1/3 and v["averagePrice"] == px
    assert v["components"]["opportunity"] == (10 if side=="BUY" else -10)
    assert v["components"]["delay"] == (1 if side=="BUY" else -1)
    assert len(v["fills"])==1 and v["opening"]["estimate"] is not None
    assert d["lesson"] is None or d["lesson"]["total"] is None
    assert read(rows,[2])["lesson"]["total"] == expected
    assert read(rows,[0,1]) == d


def test_risk_reversal_closes_old_remaining_and_opens_only_the_approved_sell():
    book = dict(rebalancePlan=plan(AT,300))
    first = tick(book,AT,10,0)
    leg = book["rebalancePlan"]["legs"][CODE]
    leg.update(target=0,riskReason="触发止损")
    later = AT+timedelta(minutes=10)
    second = tick(book,later,9.9,100,[fill("BUY",10.02,10.01)])
    book["rebalancePlan"]["status"] = "已完成"
    third = tick(book,later+timedelta(minutes=10),9.8,0,[fill("SELL",9.85,9.86,.49)])
    cases = read([first,second,third],[0,1,2])["cases"]
    assert len(cases) == 2
    sell,buy = [r["ai"] for r in cases]
    assert buy["close"]["reason"] == "触发止损" and buy["total"] == -13.
    assert sell["opening"]["before"] == 100 and sell["opening"]["price"] == 9.9
    assert sell["remaining"] == 0 and sell["total"] == 10.49


def test_hold_missing_benchmark_and_rule_only_replacement():
    book = dict(rebalancePlan=plan(AT,100))
    assert tick(book,AT,10,100)["executionQualityEvents"] == []
    first = tick(book,AT,10,0,source="rule")
    book["rebalancePlan"] = plan(AT+timedelta(minutes=5),0)
    second = tick(book,AT+timedelta(minutes=5),None,0,source="rule")
    case = read([first,second],[0,1])["cases"][0]
    assert "ai" not in case and case["rule"]["total"] is None
    assert case["rule"]["close"]["reason"] == "后续计划替换"
    assert read([dict(at=AT.isoformat())],[0]) == dict(cases=[],lesson=None,recorded=False)


def test_stopping_both_books_ends_pending_targets_but_preserves_the_last_close_report():
    ai = dict(rebalancePlan=plan(AT, 300))
    rule = dict(rebalancePlan=plan(AT, 500))
    point = tick(ai, AT, 10., 0)
    point["executionQualityEvents"].extend(tick(rule, AT, 10., 0, source="rule")["executionQualityEvents"])
    ai["ruleShadow"] = rule
    stopped_at = (AT + timedelta(minutes=1)).isoformat()
    quality.stop(ai, stopped_at)
    quality.stop(ai, stopped_at)
    assert len(ai["executionStop"]["events"]) == 2
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE paper_point (id,at,point)")
        db.execute("INSERT INTO paper_point VALUES(17,?,?)", (point["at"],json.dumps(point)))
        audit = quality.report(db,17,[point],SimpleNamespace(rebalance="DAILY"),stopped=ai["executionStop"])
    for source in ("ai","rule"):
        leg = audit["cases"][0][source]
        assert leg["close"]["end"] == stopped_at and leg["total"] is None
        assert leg["close"]["reason"] == "账户已停止，剩余调仓取消"
    assert audit["lesson"]["end"] is None
