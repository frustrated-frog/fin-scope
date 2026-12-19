import json
import os
from copy import deepcopy
from datetime import date, datetime
from statistics import fmean

import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_decay_feedback as feedback
from finscope_market_data.paper import (
    cross_job,
    cross_mechanism_study,
    cross_revision,
    daily_python,
)
from finscope_market_data.paper import cross_position_ledger as ledger
from finscope_market_data.paper import cross_research_feedback as research
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.risk_factors import BENCHMARK

DAYS = ["2026-07-01"]
for _ in range(41):
    DAYS.append(str(next_session(date.fromisoformat(DAYS[-1]))))
CUTOFF = datetime.fromisoformat("2026-12-14T15:00:00+08:00")


class IndexOnly:
    def __init__(self, root):
        self.path = root / "snapshots.db"
        self.reads = 0
        self.late = False

    def research_prices(self, keys, first, last, *, as_of):
        assert keys == {BENCHMARK}
        assert (first, last, as_of) == (DAYS[0], DAYS[-1], CUTOFF)
        self.reads += 1
        if self.late:
            return {}
        return {BENCHMARK: {day: (100, 100, "NONE", 1000) for day in DAYS}}


def sample():
    values = [0] + [1000] * 20 + [1000 - i for i in range(1, 22)]
    curve = [[day, (8995 + v) / 10000 if v else 1, 1] for day, v in zip(DAYS, values, strict=True)]
    marks = {
        day: {
            "holdings": {"600001": 100} if v else {},
            "cash": 8995 if v else 10000,
            "receivable": 0,
            "positionValues": {"600001": v} if v else {},
            "earnedCash": {},
        }
        for day, v in zip(DAYS, values, strict=True)
    }
    peer = {"net": 0, "fees": 0, "fills": 0, "staleMarks": 0, "missingRaw": 0, "unresolvedActionDays": 0}
    main = {
        **peer,
        "net": curve[-1][1] - 1,
        "fills": 1,
        "fees": 5,
        "holdings": 1,
        "heldMarks": 41,
        "exposureDays": 42,
        "meanExposure": fmean(v / (8995 + v) for v in values),
    }
    return {
        "start": DAYS[0],
        "end": DAYS[-1],
        "days": 42,
        "strategy": main,
        "control": peer,
        "capital": 10000,
        "orders": [
            {
                "code": "600001",
                "side": "BUY",
                "action": "成交",
                "at": DAYS[1] + "T09:30:00+08:00",
                "executionOpen": 10,
                "quantity": 100,
                "price": 10,
                "fee": 5,
            }
        ],
        "controlOrders": [],
        "indexCurve": dict.fromkeys(DAYS, 1),
        "benchmark": 0,
        "curve": curve,
        "positionLedger": marks,
        "tradeReview": {"trades": [], "unallocated": 0},
        "controlReview": {"trades": [], "unallocated": 0},
        "openingGaps": {},
        "unresolved": [],
        "actionErrors": {},
    }


def signal(dev):
    return {k: dev[k] for k in ("start", "end", "days")}


def read(store, dev, *, cutoff=CUTOFF, unavailable=(), declared=None):
    return feedback.development(
        store,
        1,
        "QUALITY",
        dev,
        10000,
        cutoff,
        unavailable,
        signal=signal(dev) if declared is None else declared,
        source="日线",
    )


def test_odd_split_keeps_previous_holdings_and_only_includes_prior_development_aggregates(tmp_path):
    store = IndexOnly(tmp_path)
    dev = sample()
    original = deepcopy(dev)
    (obs,) = read(store, dev)
    assert dev == original and store.reads == 1
    assert set(obs) == {"job", "source", "start", "end", "detail", "diagnosis"} and obs["end"] == DAYS[-1]
    lead = obs["diagnosis"]
    assert lead["stage"] == "carry" and lead["metric"] == "NET"
    assert lead["before"]["end"] == lead["after"]["base"] == DAYS[20]
    assert lead["before"]["days"] == 19 and lead["after"]["days"] == 21
    assert lead["contributionChange"] < 0 and lead["unitChange"] < 0
    assert DAYS[20] in obs["detail"] and "20 / 21 日" in obs["detail"]
    assert "续持 -1.00" in obs["detail"] and "税费 +0.25" in obs["detail"]
    assert "600001" not in obs["detail"] and "留出" not in obs["detail"]


def test_late_reconstructed_positions_or_quotes_are_not_available_to_author(tmp_path):
    store = IndexOnly(tmp_path)
    dev = sample()
    marks = dev.pop("positionLedger")
    path = ledger.archive_path(tmp_path, 1, "QUALITY", "development", dev)
    path.parent.mkdir()
    assert read(store, dev) == []
    path.write_text(json.dumps(marks))
    os.utime(path, (CUTOFF.timestamp() + 1,) * 2)
    assert read(store, dev) == [] and not store.reads
    os.utime(path, (CUTOFF.timestamp() - 1,) * 2)
    assert read(store, dev) and store.reads == 1
    store.late = True
    assert read(store, dev) == []


def test_no_unverified_or_same_day_evidence(tmp_path):
    store = IndexOnly(tmp_path)
    dev = sample()
    assert not read(store, dev, declared={**signal(dev), "start": DAYS[1]})
    assert not read(store, dev, cutoff=datetime.fromisoformat(DAYS[-1] + "T23:00:00+08:00"))
    assert not read(store, dev, unavailable=[DAYS[4]])
    assert not read(store, {**dev, "days": 40})
    dev["strategy"]["unresolvedActionDays"] = 1
    assert not read(store, dev) and not store.reads


def seed(lab, minute):
    dev = sample()
    program = {
        "family": "QUALITY",
        "cadence": "DAILY",
        "name": "分组",
        "hypothesis": "同组质量",
        "code": "def decide(ctx): return {}",
    }
    request = {
        "dynamicUniverse": True,
        "researchDate": "2026-12-11",
        "portfolioAware": True,
        "capital": 10000,
        "direction": {"pool": "MARKET_DAILY"},
        "programs": [program],
        "researchSource": {"id": "reversal"},
    }
    holdout = {
        "end": "2026-12-11",
        "private": "禁止作为研发输入",
        "strategy": {"net": -1234},
        "control": {"fees": 5678},
    }
    execution = {"development": dev, "holdout": holdout}
    study = {
        "selection": {"mode": "MARKET_DAILY", "sessions": {}},
        "family": "QUALITY",
        "portfolioAware": True,
        "versions": [],
        "development": signal(dev),
        "holdout": holdout,
        "review": "不得传入复盘结论",
        "funding": {"amount": 10000},
        ("execution" if minute else "dailyExecution"): execution,
    }
    if minute:
        study["validation"] = {"mechanism": "reversal"}
        execution["method"] = cross_mechanism_study.METHOD
    result = {"asOf": request["researchDate"], "image": "frozen", "studies": {"QUALITY": study}}
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute(
            "INSERT INTO paper_job(id,state,request,created,auto_key) VALUES(1,'DONE',?,?,?)",
            (
                json.dumps(request),
                "2026-12-11T18:00:00+08:00",
                "daily-candidate:reversal" if minute else "ordinary",
            ),
        )
        cross_job.save(db, 1, result)
    return result


@pytest.mark.parametrize("minute", [True, False])
def test_each_author_route_carries_only_development_even_when_holdout_outcome_changes(tmp_path, minute):
    store = IndexOnly(tmp_path)
    lab = PaperLab(tmp_path / "paper.db", None, index_store=store)
    raw = seed(lab, minute)

    def author():
        with lab.db() as db:
            if minute:
                candidate = cross_revision.choose(db, CUTOFF, CUTOFF, store)
                return research.material(candidate[1])
            _, studies = daily_python.dynamic_revisions(db, CUTOFF, store=store)
            return daily_python.revision_summary(studies["dynamic-study-1"])

    before = author()
    obs = before["observations"][-1]
    assert obs["source"] == ("五分钟" if minute else "日线") + "开发段分期"
    assert obs["diagnosis"]["stage"] == "carry"
    assert obs["end"] == DAYS[-1] and "续持 -1.00" in obs["detail"]
    text = json.dumps(before, ensure_ascii=False)
    assert not any(s in text for s in ("禁止作为研发输入", "不得传入复盘结论", "-1234", "5678", "holdout"))
    raw["studies"]["QUALITY"]["holdout"]["strategy"]["net"] = 999
    with lab.db() as db:
        cross_job.save(db, 1, raw)
    assert author() == before
