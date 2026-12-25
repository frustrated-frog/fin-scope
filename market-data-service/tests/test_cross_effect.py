import ast
import json
import subprocess
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_cross_revision import fixture

from finscope_market_data.paper import (
    cross_effect,
    cross_effect_replay,
    cross_enrollment,
    cross_job,
    cross_protocol,
    daily_python,
)
from finscope_market_data.paper.alpha_daily import save
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.python_runtime import GUEST, PythonStrategy

DAYS = ("2026-12-07", "2026-12-08", "2026-12-09")
CODE = "600001"


def event(day, *, quantity=100, request=100, code=CODE):
    return {
        "at": day + "T09:30:00",
        "code": code,
        "side": "BUY",
        "action": "成交" if quantity else "未成交",
        "quantityRequested": request,
        "quantity": quantity,
        "price": 10.0,
        "fee": 5.0,
        "fillStatus": "FILLED" if quantity == request else "PARTIAL" if quantity else "UNFILLED",
    }


def sample():
    return {"decisions": {d: [{}, {}] for d in DAYS}}, {
        "curve": [[d, 1.0, 1.0] for d in DAYS],
        "orders": [],
        "controlOrders": [],
    }


@pytest.mark.parametrize(
    "checks,reason",
    [
        (None, "缺少有效触发记录"),
        ({}, "前置条件"),
        ({CODE: None}, "输入缺失"),
        ({CODE: False}, "条件未触发"),
        ({CODE: True}, "条件已触发"),
    ],
)
def test_unknown_inputs_and_unchanged_targets_are_distinct(checks, reason):
    phase, execution = sample()
    phase["decisions"][DAYS[-1]][0] = {CODE: 0.7}
    data = {DAYS[0]: checks, DAYS[1]: {}, DAYS[-1]: {CODE: True}}
    report = cross_effect.phase_report(phase, execution, data, [])
    assert reason in report["reason"]
    assert report["decisionDays"] == 2 and report["excludedDays"] == 1
    assert report["targetDays"] == report["orderDays"] == report["fillDays"] == 0
    assert report["hits"] == report["hitSameTargetDays"] == int(checks == {CODE: True})


def test_target_differences_and_equal_fills_despite_rejections_or_partial_orders():
    phase, execution = sample()
    phase["decisions"][DAYS[0]][0] = {CODE: 0.2}
    execution["orders"] = [event(DAYS[1], quantity=0), event(DAYS[-1], request=200)]
    execution["controlOrders"] = [event(DAYS[-1])]
    report = cross_effect.phase_report(phase, execution, {DAYS[0]: {CODE: True}}, [])
    assert report["reason"] == "目标有差异，成交相同"
    assert report["targetDays"] == report["targetSameFillDays"] == 1
    assert report["orderDays"] == 2 and not report["fillDays"]
    execution["controlOrders"][0]["code"] = "000001"
    report = cross_effect.phase_report(phase, execution, None, [])
    assert report["fillDays"] == 1 and report["examples"][0]["fillChanged"] is False


def test_calendar_gap_and_last_signal_never_count_as_executable_checks():
    phase, execution = sample()
    execution["curve"].pop(1)
    result = cross_effect.phase_report(phase, execution, None, [])
    assert not result["decisionDays"] and "没有可核对" in result["reason"]


def test_guest_reports_only_main_signal_without_changing_legacy_result():
    source = """def decide(ctx):
    for code in ctx["rows"]:
        if ctx["rows"][code]["trigger"]:
            return {code: 0.2}
    return {}
"""
    with pytest.raises(ValueError):
        cross_effect_replay.instrument(source, 2)
    probe = cross_effect_replay.instrument(source, 3)
    assert "revision_check" in ast.unparse(ast.parse(probe))
    runtime = PythonStrategy(probe, "test")
    rows = {CODE: {"trigger": True}}

    # Only the test's own literal strategy runs here. Archived programs always run inside Docker.
    def exchange(context):
        raw = json.dumps(probe) + "\n" + json.dumps(context) + "\n"
        proc = subprocess.run(
            [sys.executable, "-I", "-c", GUEST], input=raw, text=True, check=True, capture_output=True, timeout=5
        )
        return json.loads(proc.stdout)

    runtime.exchange = exchange
    assert runtime.decide_cross_section(rows, DAYS[0], capital=10000) == {CODE: 0.2}
    rows[CODE]["trigger"] = False
    assert runtime.decide_cross_section(rows, DAYS[0], control=True, capital=10000) == {}
    assert runtime.revision_checks == {DAYS[0]: {CODE: True}}
    runtime.exchange = lambda _: {"result": {}, "checks": {"000001": True}}
    runtime.decide_cross_section(rows, DAYS[1], capital=10000)
    assert runtime.revision_checks[DAYS[1]] is None


@pytest.mark.parametrize(
    "initial, reason",
    [
        ("def decide(ctx): return ctx.get('rawHighs', {})", "不可用的 ctx 字段 rawHighs"),
        (
            (
                "def shorten(weak): return revision_check('*', weak)\n"
                "def decide(ctx):\n"
                "    if not ctx.get('rows'): return None\n"
                "    raise RuntimeError('no lot history')"
            ),
            "缺少可返回组合的 decide(ctx)",
        ),
        (
            (
                "def shorten(weak): return revision_check('*', weak)\n"
                "def decide(ctx): return ctx['previousTargets']"
            ),
            "实际引用的分支",
        ),
    ],
)
def test_missing_contract_fields_trigger_one_pre_freeze_correction(tmp_path, initial, reason):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab)
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=1").fetchone()[0])
    original = request["programs"][0]
    request.update(portfolioAware=True, dynamicParent={"program": original, "job": 1}, researchSource={})
    attempts = []

    def invoke(schema, prompt):
        attempts.append(prompt)
        valid = "def decide(ctx): return None if revision_check('*', ctx['cash'] > 0) else {}"
        code = initial if len(attempts) == 1 else valid
        return schema(
            **{**original, "code": code, "screen": dict(original["screen"], factors=[], industryRelative=False)}
        )

    child = cross_protocol.author_dynamic(invoke, request, "2026-08-03", 12)
    assert "revision_check" in child.code and len(attempts) == 2 and reason in attempts[1]
    assert "没有逐批交易日龄、父版留席原因" in attempts[0]
    assert request["programs"][0] == original
    code = "ctx['upperLimits'], ctx.get('holdingTiming'), ctx['rows'].get('cap')"
    assert cross_effect.unavailable(code, {"dailyTiming": True}) == ["upperLimits"]
    assert cross_effect.unavailable(code, {}) == ["holdingTiming", "upperLimits"]


def test_decision_probe_follows_used_helpers_and_ignores_unreachable_or_unused_checks():
    helpers = (
        "def check(value): return revision_check('*', value > 0)\n"
        "def active(ctx): return check(ctx['cash'])\n"
    )
    live = "def decide(ctx): return {} if active(ctx) else None"
    assert cross_effect.probe_problem(helpers + live, {}) is None
    callback = live.replace("active(ctx)", "any(map(check, [ctx['cash']]))")
    assert cross_effect.probe_problem(helpers + callback, {}) is None
    for body in (
        "    return {}\n    return active(ctx)",
        "    def unused(): return check(ctx['cash'])\n    return {}",
        "    if not ctx['rows']: return None\n    raise RuntimeError()\n    return active(ctx)",
        "    return {}",
    ):
        assert cross_effect.probe_problem(helpers + "def decide(ctx):\n" + body, {})


@pytest.mark.parametrize("replacement", [
    "return revision_check('*', None)",
    "return revision_check('*', True)",
    "return revision_check('*', None if ctx['cash'] else None)",
    "revision_check('*', ctx['cash'] > 0); return {}",
    "return {}",
    "return revision_check('*', ctx['unknown'] > 0)",
    "raise RuntimeError('unavailable')",
])
def test_inert_revision_is_corrected_once_and_rechecked_before_freezing(tmp_path, replacement):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab)
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=1").fetchone()[0])
    original = request["programs"][0]
    request.update(portfolioAware=True, dynamicParent={"program": original, "job": 1}, researchSource={})
    attempts = []

    def invoke(schema, prompt):
        attempts.append(prompt)
        body = "return None if revision_check('*', None) else {}" if len(attempts) == 1 else replacement
        return schema(**{
            **original, "code": "def decide(ctx): " + body,
            "screen": {**original["screen"], "factors": [], "industryRelative": False},
        })

    with pytest.raises(ValueError, match="纠正后仍"):
        cross_protocol.author_dynamic(invoke, request, "2026-08-03", 12)
    assert len(attempts) == 2 and "固定条件" in attempts[1]
    assert "买入开盘" in attempts[0] and request["programs"][0] == original


def test_only_missing_inputs_are_not_a_negative_experiment_or_a_new_parent(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab, published=False)
    cutoff = datetime.fromisoformat("2026-12-10T15:00:00+08:00")
    with lab.db() as db:
        result = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=1").fetchone()[0])
        study = result["studies"]["QUALITY"]
        stats = {"checked": 0, "missing": 77}
        study["revisionEffect"] = {"development": stats, "holdout": {"checked": 0}}
        cross_job.save(db, 1, result)
        assert "有效判断" in cross_enrollment.assess(study)[1][0]
        assert daily_python.dynamic_revisions(db, cutoff) == ({}, {})
        stats.update(checked=1, hits=0)
        cross_job.save(db, 1, result)
        assert cross_effect.untested_reason(study) is None
        assert "dynamic-study-1" in daily_python.dynamic_revisions(db, cutoff)[1]
        stats.update(checked=0, missing=0)
        assert cross_effect.untested_reason(study) is None
    code = "if revision_check('*', None if value is None else value < 0): pass"
    assert cross_effect.probe_problem(code, {}) is None


def test_verified_supplement_rejects_drift_and_never_leaks_future_or_holdout(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab, published=False)
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=1").fetchone()[0])
        request.update(portfolioAware=True, dynamicParent={"job": 99})
        db.execute("UPDATE paper_job SET request=? WHERE id=1", (json.dumps(request),))
        phase, execution = sample()
        phase["end"] = DAYS[-1]
        study = {
            "development": phase,
            "holdout": phase,
            "dailyExecution": {"development": execution, "holdout": execution},
        }
        cross_job.save(db, 1, {"studies": {"QUALITY": study}})
        raw = db.execute("SELECT request,result FROM paper_job JOIN paper_walk_result ON job=id").fetchone()
        extra = cross_effect.report(request, study)
        extra.update(created="2026-12-10T16:00:00+08:00", probeLine=3)
        extra["holdout"]["reason"] = "HIDDEN"
        path = cross_effect.path_for(tmp_path, 1)
        path.parent.mkdir()
        save(path, {"job": 1, "digest": cross_effect.digest(*raw), "report": extra})
        assert cross_effect.supplement(tmp_path, 1, raw[0], raw[1] + " ") is None
        before = datetime.fromisoformat("2026-12-10T16:00:00+08:00")
        after = datetime.fromisoformat("2026-12-11T16:00:00+08:00")
        assert not cross_effect.history(db, tmp_path, before)
        assert not cross_effect.history(db, tmp_path, after, 98)
        prior = cross_effect.history(db, tmp_path, after, 99)
        assert prior[0]["job"] == 1 and "HIDDEN" not in str(prior) and "holdout" not in str(prior)
        path.write_text("not json")
        assert not cross_effect.history(db, tmp_path, after)


def test_replay_only_excludes_terminal_selection_never_terminal_execution():
    phase, execution = sample()
    execution.update(strategy={}, control={}, indexCurve={}, capital=10000)
    both = {"development": execution, "holdout": execution}
    study = {"development": phase, "holdout": phase, "dailyExecution": both, "selection": {"sessions": {}}}
    selection = SimpleNamespace(sessions={DAYS[-1]: {"ready": ["000002"]}})
    replay = (phase, phase, both)
    assert cross_effect_replay.verify(study, selection, replay)
    selection.sessions[DAYS[0]] = {"ready": [CODE]}
    with pytest.raises(ValueError, match="初筛"):
        cross_effect_replay.verify(study, selection, replay)
    both = dict(both, development=dict(execution, orders=[event(DAYS[-1])]))
    with pytest.raises(ValueError, match="净值"):
        cross_effect_replay.verify(study, selection, (phase, phase, both))


def test_review_receives_both_phases_and_reports_the_correct_control():
    phase, execution = sample()
    study = {
        "family": "QUALITY",
        "name": "质量迭代",
        "hypothesis": "改变入场时机",
        "falsifier": "换手未降低",
        "controlDescription": "原主策略",
        "development": phase,
        "holdout": phase,
        "selection": {"mode": "MARKET_DAILY"},
        "dailyExecution": {"development": execution, "holdout": execution},
    }
    request = {"programs": [{"code": "ctx.get('rawHighs')"}], "revisionTrigger": {"kind": "LEADER"}}
    study["revisionEffect"] = cross_effect.report(request, study, {})

    def review(schema, prompt):
        assert '"comparator": "PARENT"' in prompt and "rawHighs" in prompt and "触发情况无法验证" in prompt
        assert '"revisionEffect"' in prompt and prompt.count('"decisionDays": 2') == 2
        return schema(decisions=[{"family": "QUALITY", "observe": False, "reason": "未验证新增条件"}])

    assert not cross_protocol.review_batch(review, {"QUALITY": study})["QUALITY"].observe


def test_instrumentation_is_not_a_new_rule_and_rights_differences_are_audited():
    source = "def decide(ctx): return ctx['cash'] > 10"
    traced = "def decide(ctx): return revision_check('*', ctx['cash'] > 10)"
    assert cross_effect.signature(source) == cross_effect.signature(traced)
    phase, execution = sample()
    execution.update(strategy={"unresolvedActionDays": 5}, control={}, indexCurve={}, capital=10000)
    both = {"development": execution, "holdout": execution}
    study = {"development": phase, "holdout": phase, "dailyExecution": both, "selection": {"sessions": {}}}
    selection = SimpleNamespace(sessions={})
    replay = phase, phase, dict(both, development=dict(execution, strategy={"unresolvedActionDays": 4}))
    assert cross_effect_replay.verify(study, selection, replay)["rightsChanges"] == [
        {"phase": "development", "side": "strategy", "archived": 5, "replay": 4}
    ]
    replay[-1]["development"]["strategy"]["fees"] = 1.0
    with pytest.raises(ValueError, match="账户指标"):
        cross_effect_replay.verify(study, selection, replay)
