import json
from datetime import timedelta

import pytest
from test_cross_research_feedback import CUTOFF, sample

from finscope_market_data.paper import cross_phenomena as ideas
from finscope_market_data.paper.lab import PaperLab


def test_market_windows_use_the_fixed_left_universe_and_exclude_incomplete_future_windows(tmp_path, monkeypatch):
    days = ideas.sessions_before("2026-11-02", 181)[::-5][::-1]
    rows = {}
    for i, day in enumerate(days):
        rows[day] = {
            "close": 100 + i,
            "breadth": 0.55 if i % 2 else 0.45,
            "covered": 101,
            "universe": 190,
            "sectors": {k: {"move": (-1 if i % 2 else 1) + k * 0.01} for k in range(20)},
        }

    def load(root, day, cutoff):
        assert day < "2026-11-02" and cutoff == CUTOFF
        return rows.get(day)

    monkeypatch.setattr(ideas.cross_environment, "load", load)
    a, b = ideas.market(tmp_path, CUTOFF, "2026-11-02")
    assert a["id"] == ideas.BREADTH and b["id"] == ideas.SECTORS
    assert a["count"] == b["count"] == len(days) - 1 and a["end"] == days[-1]
    del rows[days[2]]
    rows[days[5]]["covered"] = 10
    c, d = ideas.market(tmp_path, CUTOFF, "2026-11-02")
    assert c["count"] == d["count"] == a["count"] - 4
    assert c["fingerprint"] != a["fingerprint"]
    assert list(ideas.market(tmp_path, CUTOFF, "2026-01-15")) == []


def test_industry_ties_and_lost_sectors_never_change_the_baseline():
    left = {k: {"move": float(k)} for k in range(10)}
    after = {k: {"move": float(k)} for k in range(11)}
    assert ideas.industry_gap(left, after)["gap"] == 5
    assert ideas.industry_gap(left, {**after, 10: {"move": 300}})["gap"] == 5
    assert ideas.industry_gap(left, {i: v for i, v in after.items() if i != 4}) is None
    assert ideas.industry_gap({**left, 8: left[7]}, after) is None


def test_flow_uses_fixed_signal_names_and_exact_session_vintage_and_missing_outcome_blocks_only_its_window(
    tmp_path,
):
    days = ideas.sessions_before("2026-10-30", 42)
    through = days[-1]
    codes = [f"{600000 + n}" for n in range(120)]
    folder = tmp_path / "strategy-trials" / "daily-flow" / through
    folder.mkdir(parents=True)
    sessions = {}
    for i in range(3, len(days) - 2, 4):
        sessions[days[i]] = {
            "candidates": codes,
            "ready": codes,
            "flowCoverage": {"screened": 120, "complete": 120, "dates": days[i - 3 : i]},
        }
    for n, code in enumerate(codes):
        flows = dict.fromkeys(days, 1)
        for i in range(3, len(days) - 2, 4):
            flows[days[i - 2]] = 1 if n < 60 else -1
            flows[days[i + 1]] = 1 if n >= 60 else -1
        payload = {
            "code": code,
            "through": through,
            "source": ideas.cross_flows.SinaCapitalFlowProvider.provider_code,
            "retrievedAt": CUTOFF.isoformat(),
            "values": flows,
        }
        path = folder / f"{code}.json"
        path.write_text(json.dumps(payload))
    dev = {"start": days[0], "end": through, "days": 42, "curve": [[d] for d in days]}
    record = (1, CUTOFF, through, dev, sessions)
    result = ideas.flows(tmp_path, record)
    assert result["count"] == 10 and "0.0%、100.0%" in result["detail"]
    assert ideas.flows(tmp_path, (1, CUTOFF - timedelta(seconds=1), through, dev, sessions)) is None
    del flows[days[4]]
    path.write_text(json.dumps(payload))
    assert ideas.flows(tmp_path, record) is None


def paired():
    dev = sample()
    for i in range(9):
        code = str(600000 + i)
        dev["controlOrders"].append({**dev["orders"][0], "code": code})
        dev["control"]["fills"] += 1
        dev["contributions"]["stocks"].append({"code": code, "onlyControl": 1, "onlyStrategy": 0, "shared": 0})
    return dev


@pytest.mark.parametrize(
    "skip", ["personal", "late", "overlap", "parent", "missing", "invalid", "bad_funding", "outstanding", "ok"]
)
def test_feed_requires_completed_prior_full_market_books_and_never_discloses_holdout(tmp_path, skip):
    lab = PaperLab(tmp_path / "lab.db", None)
    request = {
        "researchDate": "2026-11-30",
        "direction": {"pool": "MARKET_DAILY"},
        "portfolioAware": True,
        "capital": 10000,
    }
    dev = paired()
    created = CUTOFF - timedelta(days=1)
    if skip == "personal":
        request["personalStudy"] = {}
    if skip == "late":
        created = CUTOFF
    if skip == "parent":
        request["dynamicParent"] = {}
    if skip == "bad_funding":
        request["capital"] = 5000
    if skip == "invalid":
        dev["contributions"]["residual"] = 1
    if skip == "outstanding":
        dev["control"]["unresolvedActionDays"] = 1
    result = {
        "studies": {
            "A": {
                "dailyExecution": {
                    "development": dev,
                    "holdout": {"secret": "forbidden"},
                    "unavailableDates": {"2026-10-01": 1} if skip == "missing" else {},
                }
            }
        }
    }
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute(
            "INSERT INTO paper_job VALUES(1,'DONE',?,'[]',NULL,?,'daily-candidate:test')",
            (json.dumps(request), created.isoformat()),
        )
        db.execute("INSERT INTO paper_walk_result VALUES(1,?)", (json.dumps(result),))
        cards = ideas.discover(db, tmp_path, CUTOFF, dev["end"] if skip == "overlap" else "2026-11-06")
    if skip != "ok":
        assert not cards
        return
    (item,) = cards
    assert item["job"] == 1 and item["count"] == 11 and "-39.00" in item["detail"] and "+41.00" in item["detail"]
    assert "forbidden" not in str(cards)
