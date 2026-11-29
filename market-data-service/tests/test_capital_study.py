from datetime import date, datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from finscope_market_data.paper import capital_study as cs
from finscope_market_data.paper.capital_policy import market_series
from finscope_market_data.paper.classic_recipe import Recipe
from finscope_market_data.paper.engine import SHANGHAI
from finscope_market_data.paper.lab import PaperLab


def weekdays(start, number):
    days = []
    while len(days) < number:
        if start.weekday() < 5:
            days.append(str(start))
        start += timedelta(days=1)
    return days


def test_market_history_rejects_late_breadth_and_broken_price_windows():
    days = weekdays(date(2026, 10, 9), 32)
    bars = [
        SimpleNamespace(trade_date=d, volume=1, close=100 + i, adjustment="NONE", is_complete=True)
        for i, d in enumerate(days)
    ]
    # The late snapshot is a retrospective backfill.
    store = SimpleNamespace(
        daily_history_as_of=lambda *args: bars,
        observed_breadth=lambda *args: [
            (days[21], days[22] + "T15:30:00+08:00", 0.9),
            (days[22], days[22] + "T15:30:00+08:00", 0.7),
        ],
    )
    rows = market_series(store, date.fromisoformat(days[-1]))
    assert rows[days[21]]["breadth"] is None and rows[days[22]]["breadth"] == 0.7
    assert rows[days[22]]["trend"] == "UP"
    bars[24].is_complete = False
    assert days[-1] not in market_series(store, date.fromisoformat(days[-1]))


def test_frozen_control_calibration_replay_and_idempotent_deployment(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "capital.db", None)
    days = weekdays(date(2026, 11, 2), 9)
    code = "601288"
    timeline = [dict(at=days[0] + "T09:30:00+08:00", codes=[code])]
    curve, decisions, bars = [], [], []
    market = {}
    for day in days:
        market[day] = dict(day=day, trend="DOWN", vol20=0.3, breadth=0.5)
        for clock in ("14:45", "14:50", "14:55", "15:00"):
            at = datetime.fromisoformat(day + "T" + clock + ":00+08:00")
            bars.append(
                SimpleNamespace(
                    observed_at=at,
                    open=5.0,
                    close=5.0,
                    high=5.1,
                    low=4.9,
                    volume=100000,
                    estimated_volume=False,
                    actions=[],
                )
            )
            if clock == "14:45":
                decisions.append(
                    dict(
                        at=at.isoformat(),
                        targets={code: 0.9},
                        base=[code],
                        knownAt=timeline[0]["at"],
                        candidates=[code],
                    )
                )
            if clock == "15:00":
                curve.append(dict(at=at.isoformat(), equity=10000))
    market[days[-3]]["trend"] = "UP"
    market["2026-10-30"] = dict(day="2026-10-30", trend="DOWN", vol20=0.3, breadth=0.5)
    monkeypatch.setattr(cs, "market_series", lambda *_: market)
    monkeypatch.setattr(lab.jobs, "read_panel", lambda *args, **kw: {code: bars})
    recipe = Recipe(family="TREND", maxWeight=1)
    spec = dict(
        capital=10000,
        codes=[code],
        origin="来源",
        pool="COHORT",
        source="冻结",
        rule=dict(
            kind="python",
            name="原策略",
            hypothesis="假设",
            factor="因子",
            code="source",
            image="sha256:" + "a" * 64,
            snapshot="b" * 64,
            recipe=recipe.model_dump(),
            sdkVersion=4,
            executionVersion=2,
        ),
    )
    history = dict(
        firstDay=days[0],
        lastDay=days[-1],
        days=len(days),
        curve=curve,
        decisions=decisions,
        plans=[],
        universeTimeline=timeline,
        classicSnapshots=["f"],
        engine=cs.SOURCE_ENGINE,
    )
    with lab.db() as db:
        db.execute(
            "INSERT INTO paper_version VALUES(1,'base',?,?,?)",
            (json.dumps(spec), json.dumps(history), days[0]),
        )
    report = cs.run(lab, 1, "TREND")
    assert report["calibration"]["fixed"] == pytest.approx(0.35)
    assert report["first"] == days[-3] and report["accounts"] == {}
    assert cs.run(lab, 1, "TREND")["id"] == report["id"]
    dynamic, matched, fixed = report["legs"]
    assert dynamic["daily"][1]["decision"]["target"] == 0.9
    assert matched["daily"][1]["decision"]["target"] == pytest.approx(0.35)
    assert all(leg["fees"] > 0 and leg["fills"] > 0 for leg in report["legs"])
    ids = cs.deploy(lab, report["id"])
    assert set(ids) == {"MATCHED", "DYNAMIC"} and cs.deploy(lab, report["id"]) == ids
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 2
        policy = lab.spec(db, ids["MATCHED"]).rule.capitalPolicy
    assert (
        policy.fixed == report["calibration"]["fixed"] and cs.verify(lab, policy)["fees"] == matched["fees"]
    )
