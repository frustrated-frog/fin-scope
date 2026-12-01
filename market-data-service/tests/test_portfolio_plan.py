import json
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.overnight.engine import expected_times
from finscope_market_data.paper import portfolio_evaluation as ev
from finscope_market_data.paper.desk_replay import StudyQuery
from finscope_market_data.paper.portfolio_plan import analyze, size_plan


def frozen(version):
    days = [date(2026, 10, 12) + timedelta(days=i) for i in range(18)]
    frames, decisions = {}, []
    for i, day in enumerate(d for d in days if d.weekday() < 5):
        for slot in expected_times("15:00"):
            at = f"{day}T{slot}:00+08:00"
            frames[at] = {}
            for code, px in (("A", 10 + (i % 4) / 5), ("B", 12 - (i % 3) / 8)):
                frames[at][code] = SimpleNamespace(
                    open=px,
                    high=px + 0.2,
                    low=px - 0.2,
                    close=px,
                    volume=10000,
                    amount=px * 10000,
                    estimated=False,
                    actions=[],
                )
            if slot == "15:00":
                wa = (
                    (0.6 if i % 2 else 0.2) if version == 1 else (0.1 if i % 2 else 0.5)
                )
                decisions.append(dict(at=at, targets={"A": wa, "B": 0.7 - wa}))
            if slot == "10:00":
                decisions.append(dict(at=at, targets={"A": 0.4, "B": 0.3}))
    timeline = [dict(at=min(frames), codes=["A", "B"])]
    return dict(
        version=version,
        codes=["A", "B"],
        name=str(version),
        frames=frames,
        feeLimit=0,
        history=dict(decisions=decisions, plans=[], universeTimeline=timeline),
    )


def test_joint_plan_costs_risk_and_no_lookahead(tmp_path):
    sources = [frozen(1), frozen(2)]
    query = StudyQuery(mode="portfolio", version=1, second=2, capital=100000)
    db = tmp_path / "paper.db"
    out = analyze(sources, query, db)
    assert len(out["methods"]) == 4
    assert all(m["blocked"] is None for m in out["methods"])
    assert sum(s["capital"] for s in out["capital"]) == query.capital
    assert sum(r["price"] * r["target"] for r in out["stocks"]) + out["selected"][
        "cash"
    ] + out["selected"]["cost"] == pytest.approx(out["equity"], abs=0.03)
    assert out["selected"]["equity"] == pytest.approx(
        out["equity"] - out["selected"]["cost"]
    )
    assert out["selected"]["weight"] + (
        out["selected"]["cash"] + out["receivable"]
    ) / out["selected"]["equity"] == pytest.approx(1)
    assert sum(s["risk"] for s in out["stocks"]) == pytest.approx(1)
    assert out["offset"] > 0 and out["overlap"] == 2
    assert out["classified"] == 0
    attr = out["attribution"]["proposed"]
    assert attr["available"]
    assert attr["active"] == pytest.approx(
        attr["allocation"] + attr["selection"] + attr["interaction"] - attr["cost"]
    )
    held = analyze(sources, query.model_copy(update={"fraction": 0}), db)
    assert (
        all(r["delta"] == 0 for r in held["stocks"]) and held["selected"]["cost"] == 0
    )
    half = analyze(sources, query.model_copy(update={"fraction": 0.5}), db)
    assert half["selected"]["turnover"] <= out["selected"]["turnover"]
    altered = deepcopy(sources)
    for src in altered:
        for at, bars in src["frames"].items():
            if at[:10] > out["day"]:
                bars["A"].close *= 2
    later = analyze(altered, query, db)
    assert later["stocks"] == out["stocks"] and later["methods"] == out["methods"]
    assert later["attribution"]["proposed"]["active"] != attr["active"]
    last = analyze(sources, query.model_copy(update={"date": out["dates"][-1]}), db)
    assert not last["attribution"]["proposed"]["available"]


def test_risk_budget_liquidity_and_frozen_shares(tmp_path):
    src = frozen(1)
    q = StudyQuery(
        mode="portfolio",
        version=1,
        capital=100000,
        stockCap=0.05,
        industryCap=0.06,
        benchmark="FIRST",
    )
    r = analyze([src], q, tmp_path / "paper.db")
    assert all((s["desired"] or 0) <= 0.05 for s in r["stocks"])
    assert sum(s["desired"] or 0 for s in r["stocks"]) <= 0.060001
    assert all(-s["delta"] <= s["sellable"] for s in r["stocks"])
    from collections import defaultdict

    reasons = defaultdict(list)
    rows = {
        "A": dict(price=10, shares=400, sellable=100, dailyVolume=10000, stale=False),
        "B": dict(price=10, shares=0, sellable=0, dailyVolume=None, stale=False),
    }
    targets, fees, cash = size_plan(rows, {"B": 1}, None, 0, 4000, q, reasons)
    assert targets == {"A": 300, "B": 0}
    assert "T+1 冻结" in reasons["A"] and "缺实测日量" in reasons["B"]
    assert cash == 1000 - fees["A"]


def test_industry_membership_as_of_and_missing_attribution(tmp_path):
    (tmp_path / "quant").mkdir()
    rows = [
        dict(industry="881001", available_on="2026-10-12", codes=["A"]),
        dict(industry="881001", available_on="2026-10-20", codes=["B"]),
    ]
    (tmp_path / "quant/industry-membership-history.json").write_text(json.dumps(rows))
    sectors = ev.sectors_as_of(tmp_path / "paper.db", "2026-10-13", ["A", "B"])
    assert sectors == {"A": "881001", "B": ev.UNKNOWN}
    closes = {"2026-10-13": {"A": 10}, "2026-10-14": {"A": 12}}
    args = ({"A": 0.7}, {"A": 1}, sectors, closes, {"2026-10-14": {"A"}}, *closes)
    assert not ev.attribution(*args)["available"]


def test_legacy_decision_only_version_keeps_original_weights(tmp_path):
    source = frozen(1)
    query = StudyQuery(mode="portfolio", version=1)
    expected = analyze([source], query, tmp_path / "paper.db")
    del source["history"]["plans"]
    actual = analyze([source], query, tmp_path / "paper.db")
    assert actual["stocks"] == expected["stocks"]
    assert actual["comparison"] == expected["comparison"]
