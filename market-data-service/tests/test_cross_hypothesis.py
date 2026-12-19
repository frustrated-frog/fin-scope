import json
from datetime import datetime

import pytest

from finscope_market_data.paper import cross_hypothesis as hypothesis
from finscope_market_data.paper import cross_job, cross_protocol
from finscope_market_data.paper import cross_research_feedback as feedback
from finscope_market_data.paper.lab import PaperLab

CHECKS = {"checked": 2, "hits": 1, "unknownDays": 0}
DAY = "2026-11-03"


def sample():
    main = {
        "net": -0.01,
        "fills": 1,
        "fees": 5.0,
        "maximumDrawdown": 0.03,
        "unresolvedActionDays": 0,
        "missingRaw": 0,
        "staleMarks": 0,
    }
    order = {
        "at": DAY + "T09:30:00",
        "code": "A",
        "action": "成交",
        "side": "BUY",
        "price": 16.0,
        "quantity": 100,
        "fee": 5.0,
    }
    return {
        "start": DAY,
        "end": DAY,
        "days": 1,
        "capital": 10000,
        "strategy": main,
        "control": dict(main, fees=10.0, net=0.02, maximumDrawdown=0.04),
        "orders": [order],
        "controlOrders": [dict(order, code="B", quantity=900, fee=10.0)],
    }


@pytest.mark.parametrize("metric,met,gap", [("NET", False, -300), ("FEES", True, -5), ("DRAWDOWN", True, -1)])
def test_fixed_primary_objective_does_not_mask_lower_net(metric, met, gap):
    result = hypothesis.evaluate(sample(), metric, 10000, CHECKS)
    assert result == {"met": met, "gap": gap, "netGap": -300.0, "fillDays": 1}


def test_no_credit_for_missing_checks_unchanged_trades_and_unsettled_legs():
    data = sample()
    assert "未触发" in hypothesis.evaluate(data, "NET", 10000, dict(CHECKS, hits=0))["reason"]
    assert "判断" in hypothesis.evaluate(data, "NET", 10000, dict(CHECKS, unknownDays=1))["reason"]
    assert "本金" in hypothesis.evaluate(data, "NET", 20000, CHECKS)["reason"]
    data["strategy"]["maximumDrawdown"] = None
    assert "回撤" in hypothesis.evaluate(data, "DRAWDOWN", 10000, None)["reason"]
    data["controlOrders"] = data["orders"]
    assert "费用" in hypothesis.evaluate(data, "FEES", 10000, None)["reason"]
    data["control"] = data["strategy"]
    assert "相同" in hypothesis.evaluate(data, "NET", 10000, None)["reason"]
    data["control"]["staleMarks"] = 1
    assert "资料" in hypothesis.evaluate(data, "NET", 10000, None)["reason"]


def request():
    parent = {
        "family": "QUALITY",
        "cadence": "DAILY",
        "code": "def decide(ctx): return {}",
        "name": "测试",
        "hypothesis": "核对费用和换手",
        "falsifier": "换手并未降低",
        "adaptation": "保留已有持仓减少无效换手",
        "originalMethod": "行业内对照持仓",
        "controlDescription": "不加换手限制",
        "start": "2026-09-01",
        "holdoutDays": 10,
        "screen": {
            "filters": [],
            "count": 10,
            "rankBy": "roe",
            "descending": True,
            "factors": [],
            "industryRelative": False,
        },
    }
    basis = {
        "job": 12,
        "source": "日线开发段",
        "start": "2026-07-01",
        "end": "2026-08-01",
        "detail": "税费合计 50 元",
    }
    return {
        "capital": 10000,
        "portfolioAware": True,
        "direction": {"pool": "MARKET_DAILY"},
        "dynamicParent": {
            "program": parent,
            "job": 12,
            "observations": [basis],
            "review": "PRIVATE",
            "performance": {"holdout": "PRIVATE"},
        },
        "researchSource": {},
    }


@pytest.mark.parametrize("index", [1, 2])
def test_invalid_evidence_retry_is_bounded_and_persists_basis_with_source_before_simulation(tmp_path, index):
    req = request()
    calls = []

    def author(model, prompt):
        calls.append(prompt)
        assert "PRIVATE" not in prompt and "税费合计 50 元" in prompt
        return model(
            **{
                **req["dynamicParent"]["program"],
                "code": "def decide(ctx): return None if revision_check('*', ctx['cash'] <= 0) else {}",
            },
            evidenceNumber=0 if len(calls) == 1 else index,
            primaryMetric="FEES",
            counterexample="强趋势下持有旧仓会错过新机会",
        )

    if index == 2:
        with pytest.raises(ValueError, match="依据序号无效"):
            cross_protocol.author_dynamic(author, req, "2026-09-02", 11)
        assert len(calls) == 2 and "revisionPlan" not in req
        return
    candidate = cross_protocol.author_dynamic(author, req, "2026-09-02", 11)
    assert len(calls) == 2 and "依据序号无效" in calls[1]
    assert req["revisionPlan"]["comparator"] == "INTERNAL"
    lab = PaperLab(tmp_path / "paper.db", None)
    job = lab.jobs.submit(req)["jobId"]
    cross_job.persist_programs(lab.jobs, job, req, [candidate])
    with lab.db() as db:
        saved = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (job,)).fetchone()[0])
    assert saved["revisionPlan"]["basis"] == req["dynamicParent"]["observations"][0]
    assert saved["revisionPlan"]["frozenAt"] and saved["revisionPlan"]["metric"] == "FEES"
    assert cross_protocol.DynamicProgram.model_validate(saved["programs"][0]).holdoutDays == 11
    assert "revisionTest" not in saved


def test_segment_results_are_independent_and_only_prior_development_returns_to_author():
    frozen = {"metric": "FEES", "change": "提高换仓要求", "comparator": "PARENT"}
    req = {"revisionPlan": frozen, "capital": 10000}
    execution = {
        "development": sample(),
        "holdout": dict(sample(), start="2026-11-04", end="2026-11-04"),
        "unavailableDates": {"2026-11-04": "MISSING"},
    }
    row = {"dailyExecution": execution, "revisionEffect": {"development": CHECKS, "holdout": CHECKS}}
    hypothesis.attach(req, row)
    result = row["revisionTest"]
    assert result["development"]["met"] and "缺口" in result["holdout"]["reason"]
    assert "holdout" not in frozen and "development" not in frozen
    assert not feedback.previous_test(row, datetime.fromisoformat(result["assessedAt"]))
    prior = feedback.previous_test(row, datetime.fromisoformat("2099-01-01T15:00:00+08:00"))
    assert prior["previousTest"]["development"]["netGap"] == -300
    assert "holdout" not in str(prior)
