import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import allocation_observation as study, allocation_options
from finscope_market_data.paper.classic_recipe import Recipe


def bar(at, price):
    return SimpleNamespace(observed_at=at, open=price, close=price, high=price * 1.01,
                           low=price * .99, volume=100000)


def test_cohort_uses_only_new_bars_and_records_net_without_changing_parent(monkeypatch):
    def risk(weights, *_):
        return weights, {"annualVol": .1 if any(weights.values()) else 0.}

    monkeypatch.setattr(allocation_options, "risk_of", risk)
    db = sqlite3.connect(":memory:")
    db.executescript(study.SCHEMA)
    recipe = Recipe(family="AI_TREND", period="1d", holdings=3, maxFeeBps=60, targetVol=.2, exposure=.9)
    code, pricey = "600001", "600002"
    at = datetime.fromisoformat("2026-12-03T14:45:00+08:00")
    due = datetime.fromisoformat("2026-12-04T14:45:00+08:00")

    def signal(c, score, price):
        return dict(id=c, score=score, at=at.isoformat(), expires=due.isoformat(),
                    formationPrice=price, expectedReturn=-.02)

    point = {"selection": {
        "signals": {code: signal(code, 2, 10.), pricey: signal(pricey, 1, 60.)},
        "ai": {"evidence": {"signalAt": at.isoformat(), "candidates": {},
                            "ceilings": {code: .3, pricey: .3}}},
    }}

    def update(when, price, account=17, seen=None):
        bars = {code: [bar(when, price)], pricey: [bar(when, 60.)]}
        checked = {c: {"from": "2026-12-03", "through": str(when.date())} for c in bars}
        with db:
            study.observe(db, account, point, bars, checked, recipe, 10000., when,
                          seen or when + timedelta(seconds=10))

    update(at, 10., seen=at + timedelta(days=1))
    assert study.report(db, 17, "") == []
    update(at, 10.)
    update(at, 10.)
    update(at, 10., account=3)
    assert study.report(db, 3, "") == []
    (row,) = study.report(db, 17, "")
    assert row["arms"]["original"]["targets"] == {}
    assert row["arms"]["lots"]["targets"] == {code: 300}
    assert "不足一个交易单位" in row["originalLimits"]["FULL"][pricey]
    assert row["arms"]["lots"]["net"] is None
    update(at + timedelta(minutes=5), 10.)
    assert study.report(db, 17, "")[0]["arms"]["lots"]["fills"] == 0
    update(at + timedelta(minutes=10), 10.)
    assert study.report(db, 17, "")[0]["arms"]["lots"]["fills"] == 1
    update(due, 11.)
    update(due + timedelta(minutes=10), 11.)
    (settled,) = study.report(db, 17, "")
    assert settled["settled"]
    assert settled["arms"]["cash"]["net"] == settled["arms"]["original"]["net"] == 0.
    assert settled["arms"]["lots"]["net"] == pytest.approx((300 * (10.9945 - 10.005) - 11.65) / 10000)
    assert settled["arms"]["lots"]["fills"] == 2
    assert settled["candidates"][pricey]["net"] is None
    earlier = study.report(db, 17, "2026-12-03")[0]
    assert earlier["arms"]["lots"]["net"] is None
    assert earlier["arms"]["lots"]["fills"] == 1
    assert point["selection"]["ai"]["evidence"]["ceilings"] == {code: .3, pricey: .3}
