import json
from copy import deepcopy
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.models import DataCapability, DataEnvelope
from finscope_market_data.paper import action_history, cross_decay_recheck, cross_job
from finscope_market_data.paper import cross_decay_report as report
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.risk_factors import BENCHMARK

URL = "/v1/paper/versions/desk-studies"
FIRST = ["2026-11-02", "2026-11-03", "2026-11-04"]
LAST = ["2026-11-05", "2026-11-06", "2026-11-09"]
AS_OF = datetime.fromisoformat("2026-11-09T18:00:00+08:00")


class Quotes:
    def __init__(self):
        self.reads = []
        self.broken = False

    def research_prices(self, keys, first, last, *, as_of):
        assert as_of == AS_OF
        self.reads.append((keys, first, last))
        days = FIRST if first == FIRST[0] else LAST
        assert days[-1] == last
        if keys == {BENCHMARK}:
            return {
                BENCHMARK: {d: (100, close, "NONE", 3000) for d, close in zip(days, [100, 101, 102], strict=True)}
            }
        assert keys == {"SH:600001"}
        if self.broken:
            raise ValueError("行情档案损坏")
        return {"SH:600001": {d: (10, close, "QFQ", 300) for d, close in zip(days, [10, 11, 12], strict=True)}}


def sample(days):
    base, first, last = days
    leg = {"net": 0, "fees": 0, "fills": 0, "missingRaw": 0, "staleMarks": 0, "unresolvedActionDays": 0}
    cash = {"cash": 10000, "receivable": 0, "holdings": {}, "positionValues": {}, "earnedCash": {}}
    bought = {**cash, "cash": 8995, "holdings": {"600001": 100}, "positionValues": {"600001": 1100}}
    return {
        "start": base,
        "end": last,
        "days": 3,
        "capital": 10000,
        "strategy": {
            **leg,
            "net": 0.0195,
            "fees": 5,
            "fills": 1,
            "holdings": 1,
            "heldMarks": 2,
            "exposureDays": 3,
            "meanExposure": (1100 / 10095 + 1200 / 10195) / 3,
        },
        "control": leg,
        "curve": [[base, 1, 1], [first, 1.0095, 1], [last, 1.0195, 1]],
        "indexCurve": {base: 1, first: 1.01, last: 1.02},
        "benchmark": 0.02,
        "orders": [
            {
                "action": "成交",
                "code": "600001",
                "side": "BUY",
                "at": first + "T09:30:00+08:00",
                "price": 10,
                "executionOpen": 10,
                "quantity": 100,
                "fee": 5,
            }
        ],
        "controlOrders": [],
        "positionLedger": {base: cash, first: bought, last: {**bought, "positionValues": {"600001": 1200}}},
    }


@pytest.fixture
def desk(tmp_path, monkeypatch):
    class Clock:
        @staticmethod
        def now(zone):
            return AS_OF.astimezone(zone)

    monkeypatch.setattr(report, "datetime", Clock)
    quotes = Quotes()
    lab = PaperLab(tmp_path / "paper.db", lambda: None, index_store=quotes)
    app = FastAPI()
    app.include_router(lab.routes())

    def save(*, source="daily", private=False, pending=False, modify=None, scope=False):
        key = lab.jobs.submit({"crossSection": True, "researchDate": LAST[-1]}, "decay-fixture")["jobId"]
        request = {"portfolioAware": True, "direction": {"pool": "MARKET_DAILY"}, "capital": 10000}
        if scope:
            request.update(researchStart=FIRST[0], researchDate=LAST[-1])
        if private:
            request["personalStudy"] = True
        execution = {"development": sample(FIRST), "holdout": sample(LAST)}
        study = {
            "portfolioAware": True,
            "selection": {"mode": "MARKET_DAILY"},
            "family": "QUALITY",
            "name": "研究",
            "code": "不展示策略源码",
            "privateNote": "不展示研究提示",
            ("dailyExecution" if source == "daily" else "execution"): execution,
        }
        for phase, stage in execution.items():
            study[phase] = {k: stage[k] for k in ("start", "end", "days")}
        if modify:
            modify(study, execution)
        with lab.db() as db:
            db.execute(
                "UPDATE paper_job SET state=?,request=? WHERE id=?",
                ("RUNNING" if pending else "DONE", json.dumps(request), key),
            )
            cross_job.save(db, key, {"studies": {"QUALITY": study}})
        return {
            "mode": "alphaDecay",
            "version": 1,
            "researchJob": key,
            "researchFamily": "QUALITY",
            "trialSource": source,
        }

    with TestClient(app) as client:
        yield client, save, quotes, lab


@pytest.mark.parametrize("source", ["daily", "minute"])
def test_explicit_study_only_returns_selected_full_market_result(desk, source):
    client, save, quotes, lab = desk
    payload = save(source=source)

    def state():
        with lab.db() as db:
            return tuple(
                db.execute(
                    "SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id"
                ).fetchone()
            )

    before = state()
    r = client.post(URL, json=payload)
    assert r.status_code == 200 and "不展示" not in r.text and state() == before
    data = r.json()
    assert data["job"] == payload["researchJob"] and data["family"] == "QUALITY" and data["source"] == source
    assert data["asOf"] == AS_OF.isoformat()
    assert quotes.reads == [
        (keys, days[0], days[-1]) for days in (FIRST, LAST) for keys in ({BENCHMARK}, {"SH:600001"})
    ]
    assert data["comparison"]["delta"]["excess"] == 0
    assert "20" in data["comparison"]["reason"] and data["comparison"]["drag"] is None
    assert data["comparison"]["regimes"]["trend"]["frequency"] is None
    for phase, days in zip(report.PHASES, (FIRST, LAST), strict=True):
        result = data[phase]
        assert result["recheck"] is None
        assert (result["days"], result["active"], result["fills"], result["fees"]) == (2, 2, 1, 5)
        assert result["excess"] == pytest.approx(-0.0005) and result["gap"] == pytest.approx(0.0195)
        assert result["entries"]["paired"] == 1 and not result["rebuilt"]
        assert result["rows"][0]["stocks"][0]["observation"]["nextDay"] == days[-1]
        assert result["rows"][1]["stocks"][0]["holdingDay"] == 2
        assert result["details"]["carry"]["code"]["600001"]["mean"] == pytest.approx(result["mean"]["carry"])
        assert result["rows"][0]["market"]["reason"]


@pytest.mark.parametrize("private,pending", [(True, False), (False, True), (False, False)])
def test_invalid_anchor_or_request_cannot_fall_back_to_another_source(desk, private, pending):
    client, save, quotes, _ = desk
    query = save(private=private, pending=pending)
    cases = (
        ({},)
        if private or pending
        else (
            {"trialSource": "minute"},
            {"trialSource": "forward"},
            {"trialPhase": "development"},
            {"second": 2},
            {"partnerFamily": "OTHER"},
            {"researchFamily": "OTHER"},
            {"researchJob": 999},
        )
    )
    for change in cases:
        assert client.post(URL, json=query | change).status_code == 422
    assert not quotes.reads


@pytest.mark.parametrize(
    "bad,text",
    [
        (lambda s, e: e["holdout"]["strategy"].update(unresolvedActionDays=1), "公司权益"),
        (lambda s, e: e["holdout"]["positionLedger"][LAST[-1]].update(cash=8994), "现金"),
        (lambda s, e: e["holdout"]["orders"][0].pop("executionOpen"), "开盘参考价"),
        (lambda s, e: e["holdout"]["indexCurve"].update({LAST[1]: 1.5}), "基准不符"),
        (lambda s, e: e.update(unavailableDates={LAST[-1]: 1}), "行情缺口"),
        (lambda s, e: s["holdout"].update(start=FIRST[0]), "区间不一致"),
        (lambda s, e: e["holdout"].pop("positionLedger"), "持仓"),
    ],
)
def test_unverified_phase_never_crosses_into_a_conclusion_or_hides_good_phase(desk, bad, text):
    client, save, _, _ = desk
    r = client.post(URL, json=save(modify=bad)).json()
    assert text in r["holdout"]["reason"] and "rows" not in r["holdout"]
    assert r["development"]["entries"]["total"] == 1 and "delta" not in r["comparison"]


def test_bad_auxiliary_quotes_do_not_hide_reconciled_pnl(desk):
    client, save, quotes, _ = desk
    quotes.broken = True
    r = client.post(URL, json=save()).json()
    assert r["development"]["entries"]["missing"] and r["development"]["entries"]["paired"] == 0
    assert "delta" in r["comparison"]


def test_overlapping_dates_block_cross_phase_inference(desk):
    def overlap(study, execution):
        execution["holdout"] = deepcopy(execution["development"])
        study["holdout"] = deepcopy(study["development"])

    client, save, _, _ = desk
    result = client.post(URL, json=save(modify=overlap)).json()
    assert "重叠" in result["comparison"]["reason"] and "delta" not in result["comparison"]


@pytest.mark.parametrize(
    "issue,blocked",
    [
        ("", ""),
        ("control", "对照 2026-11-06 复核权益较原账 +0.01 元"),
        ("both", "主策略 2026-11-06 复核权益较原账 -0.01 元。对照 2026-11-06 复核权益较原账 +0.01 元"),
        ("ex", "2026-11-09 600001 存在除权"),
        ("counts", "超过前收实际持仓"),
        ("ledger", "归档的主策略持仓不一致"),
        ("stale", "持仓估值陈旧"),
        ("none", "缺少该日有效的权益"),
        ("raw", "未复权收盘价"),
    ],
)
def test_post_hoc_recheck_must_reproduce_both_legs_and_keep_the_archive(desk, monkeypatch, issue, blocked):
    client, save, quotes, lab = desk
    reads = []

    def history(capability, symbol, scope):
        assert (capability, symbol.cache_key, scope) == (
            DataCapability.CORPORATE_ACTIONS,
            "SH:600001",
            "None|None",
        )
        reads.append(symbol.code)
        if issue == "none":
            return None
        return DataEnvelope(
            symbol=symbol,
            source_code=action_history.SOURCE,
            capability=capability,
            quality_status="FRESH_PRIMARY",
            retrieved_at=AS_OF,
            data={
                "symbol": symbol,
                "items": [{"ex_date": LAST[-1] if issue == "ex" else FIRST[0], "dividend_per_share": 0.05}],
            },
        )

    def prices(self, day, default):
        if day == LAST[-1] and issue == "raw":
            return default
        return {"600001": 12 if day == LAST[-1] else 11}

    def pending(study, execution):
        segment = execution["holdout"]
        segment["strategy"]["unresolvedActionDays"] = 1
        segment["control"] = deepcopy(segment["strategy"])
        segment["controlOrders"] = deepcopy(segment["orders"])
        for point in segment["curve"]:
            point[2] = point[1]
        if issue == "ledger":
            segment["positionLedger"][LAST[1]]["cash"] += 0.01
        else:
            segment.pop("positionLedger")
        if issue in ("both", "control"):
            segment["curve"][1][2] -= 0.01 / segment["capital"]
        if issue == "both":
            segment["curve"][1][1] += 0.01 / segment["capital"]
        if issue == "counts":
            segment["control"]["unresolvedActionDays"] = 2
        if issue == "stale":
            segment["control"]["staleMarks"] = 1

    monkeypatch.setattr(cross_decay_recheck.DailyPrices, "get", prices)
    monkeypatch.setattr(quotes, "load_scoped", history, raising=False)
    payload = save(modify=pending, scope=True)

    def archive():
        with lab.db() as db:
            return db.execute(
                "SELECT result FROM paper_walk_result WHERE job=?", (payload["researchJob"],)
            ).fetchone()[0]

    original = archive()
    data = client.post(URL, json=payload).json()
    assert original == archive()
    assert not (lab.path.parent / "cross-positions-v1").exists()
    assert data["development"]["recheck"] is None
    result = data["holdout"]
    if blocked:
        assert blocked in result["reason"] and "rows" not in result and "delta" not in data["comparison"]
        return
    assert reads == ["600001"]
    assert result["rebuilt"] and (result["net"], result["control"]) == pytest.approx((0.0195, 0.0195))
    assert result["recheck"] == {"original": [1, 1], "historyDays": 1, "asOf": AS_OF.isoformat()}
    assert data["comparison"]["delta"]["excess"] == 0
