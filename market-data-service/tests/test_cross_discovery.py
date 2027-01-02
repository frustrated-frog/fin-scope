import json
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import (
    cross_candidates,
    cross_job,
    cross_mechanism_study,
    cross_mechanisms,
    cross_protocol,
    daily_python,
)
from finscope_market_data.paper import (
    cross_discovery as discovery,
)
from finscope_market_data.paper import (
    cross_phenomena as obs,
)
from finscope_market_data.paper.lab import PaperLab

CUTOFF = datetime.fromisoformat("2026-12-21T15:00:00+08:00")
DAYS = [str(CUTOFF.date() - timedelta(days=i)) for i in range(59, -1, -1)]
DAILY = {"dailyPython": True, "researchCutoff": CUTOFF.isoformat(), "researchDate": "2026-12-21"}
OLD = 'def decide(ctx):\n    return {} if ctx["control"] else None'


def card(flow=False):
    return obs.observation(
        obs.FLOWS if flow else obs.MISSED,
        "线索",
        "资金行为" if flow else "行为偏差",
        "检查同方向延续性",
        "仅增加一条限制",
        "行业轮动",
        ["prior_flows" if flow else "industry"],
        "2026-02-01",
        "2026-09-11",
        list(range(25)),
        "分组样本记录",
        job=1,
    )


def revision(jobs, day, **updates):
    data = dict(
        DAILY,
        researchDate=day,
        dynamicParent={"job": 1},
        direction={"pool": "MARKET_DAILY", "baseVersion": 1},
        programs=[{"code": OLD}],
    )
    data.update(updates)
    job = jobs.submit(data, "daily-python:" + day)["jobId"]
    with jobs.lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE',created=? WHERE id=?", (day + "T20:00:00+08:00", job))


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    store = SimpleNamespace(
        research_prices=lambda *_: {discovery.BENCHMARK: {day: (1, 1, "NONE", 1) for day in DAYS}}
    )
    lab = PaperLab(tmp_path / "paper.db", None, index_store=store)
    monkeypatch.setattr(daily_python, "pools", lambda *_: {})
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: ("2026-01-01", "2026-12-21"))
    monkeypatch.setattr(obs, "discover", lambda *_: [card(), card(True)])
    revision(lab.jobs, "2026-12-17")
    return lab.jobs


def choose(flow=False, **changes):
    source = card(flow)
    fields = {
        "pool": "MARKET_DAILY",
        "baseVersion": 0,
        "sourceId": source["id"],
        "mechanism": source["mechanism"],
        "funding": {"capital": 100000, "reason": "十只等权和整手预算"},
        "hypothesis": "主策略扣费后有更高收益",
        "comparison": "同一名单下只改一条排序规则",
        "falsifier": "主策略扣费差额不为正",
    }
    return daily_python.Direction(**{**fields, **changes})


def prepare(jobs, flow=False):
    revision(jobs, "2026-12-18")
    return daily_python.prepare(jobs, DAILY, lambda *_: choose(flow))


def candidate(field="industry"):
    data = cross_candidates.candidates()["disclosure"].model_dump(mode="json")
    data["code"] = (
        f'def decide(ctx):\n    if ctx["control"]:\n        return {{}}\n    return {{k:0 for k,r in ctx["rows"].items() if r.get("{field}")}}'
    )
    return cross_protocol.AuthoredProgram.model_validate(data)


def test_evening_slot_locks_long_window_and_rotates_without_using_holdout(jobs, monkeypatch):
    history = discovery.cross_history_window
    days = [str(CUTOFF.date() - timedelta(days=i)) for i in range(239, -1, -1)]
    window = history.describe(days, 60)
    monkeypatch.setattr(history, "options", lambda *_: [window])
    auto = daily_python.queue(jobs, CUTOFF.replace(hour=20))
    with jobs.lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (auto["jobId"],)).fetchone()[0])
    plan = daily_python.prepare(jobs, request, lambda *_: choose(sourceId="nber-30917"))
    assert plan["dailyWindow"] == window and plan["discoveryPlan"]["window"] == window
    assert len(plan["discoveryPlan"]["offered"]) == 4
    assert plan["researchStart"] == days[0] and "dynamicParent" not in plan
    assert all(source["end"] < days[0] for source in plan["discoveryPlan"]["offered"])
    assert "industry" in plan["discoveryPlan"]["unavailableInputs"]
    assert "行业资料" in discovery.problem(candidate("industry"), plan)
    revision(jobs, "2026-12-18", discoveryPlan={"source": "nber-30917"}, direction=plan["direction"])
    with jobs.lab.db() as db:
        choices = discovery.independent_sources(db, jobs.lab.path.parent, CUTOFF, days[0])
    assert {c["mechanism"] for c in choices} == {"风险溢价", "信息优势", "资金行为"}


@pytest.mark.parametrize("issue", ["clean", "concentrated", "short", "rights", "index"])
def test_stability_counts_continuous_periods_and_never_promotes_missing_evidence(issue):
    leg = dict(net=.10, fills=10, staleMarks=0, unresolvedActionDays=0, missingRaw=0)
    days = DAYS[:59] if issue == "short" else DAYS
    curve = [[d, 1. + i * .002, 1. + i * .001] for i, d in enumerate(days)]
    if issue == "concentrated":
        for row in curve[19:]:
            row[1] = 1.2
    hold = dict(strategy=leg, control=dict(leg, net=.05), benchmark=.02, start=days[0], end=days[-1],
                days=len(days), curve=curve, indexCurve={d: 1. for d in days})
    if issue == "rights":
        leg["unresolvedActionDays"] = 1
    if issue == "index":
        del hold["indexCurve"][days[1]]
    study = dict(development={"distinctDecisions": 5}, holdout={"distinctDecisions": 3},
                 dailyExecution={"development": hold, "holdout": hold})
    result = cross_job.cross_enrollment.stability(study)
    assert result["eligible"] == (issue == "clean")
    assert bool(result["reasons"]) == (issue != "clean")
    if issue == "concentrated":
        assert result["wins"] == 1 and result["blocks"][1]["net"] == 0


def test_long_window_avoids_lookahead_and_preserves_short_source_fallback(jobs, monkeypatch):
    history = discovery.cross_history_window
    days = [str(CUTOFF.date() - timedelta(days=i)) for i in range(239, -1, -1)]
    windows = [history.describe(days, 60), history.describe(days[-120:], 30)]
    monkeypatch.setattr(history, "options", lambda *_: windows)
    monkeypatch.setattr(obs, "discover", lambda *_: [dict(card(), end=days[-121]), card(True)])
    plan = prepare(jobs)
    assert plan["dailyWindow"] == plan["discoveryPlan"]["window"] == windows[1]
    assert plan["researchSource"]["end"] < plan["researchStart"] == days[-120]
    assert len(plan["discoveryPlan"]["offered"]) == 1
    program = cross_protocol.author_dynamic(lambda *_: candidate(), plan, plan["researchStart"], 30)
    discovery.validate(plan, program)
    discovery.freeze(plan)
    discovery.verify(plan, program)
    monkeypatch.setattr(obs, "discover", lambda *_: [card(True)])
    short = daily_python.prepare(jobs, DAILY, lambda *_: choose(True))
    assert "dailyWindow" not in short
    assert short["fillRaw"] and short["researchStart"] == "2026-09-12"


@pytest.mark.parametrize("pool", ["MARKET_DAILY", "MARKET_MINUTE"])
def test_independent_daily_research_uses_longest_window_only_for_daily(jobs, monkeypatch, pool):
    days = [str(CUTOFF.date() - timedelta(days=i)) for i in range(239, -1, -1)]
    locked = discovery.cross_history_window.describe(days, 60)
    monkeypatch.setattr(discovery.cross_history_window, "options", lambda *_: [locked])
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])
    monkeypatch.setattr(daily_python, "market_observations", lambda *_: [])
    plan = daily_python.prepare(jobs, DAILY, lambda *_: choose(sourceId="qlib", pool=pool))
    if pool == "MARKET_DAILY":
        assert plan["dailyWindow"] == locked
        assert plan["researchStart"] == days[0]
    else:
        assert plan["researchStart"] == "2026-09-12"
        assert "dailyWindow" not in plan


def test_cadence_requires_two_regular_revisions_and_rotates_sources(jobs):
    with jobs.lab.db() as db:
        assert not discovery.due(db, CUTOFF)
    revision(jobs, "2026-12-18", discoveryPlan={"source": obs.MISSED})
    with jobs.lab.db() as db:
        assert discovery.due(db, CUTOFF)
    calls = []

    def invoke(schema, prompt):
        calls.append(prompt)
        fields = schema.model_json_schema()["properties"]
        assert fields["sourceId"]["enum"] == [obs.FLOWS]
        assert fields["mechanism"]["enum"] == [card(True)["mechanism"]]
        assert fields["pool"]["enum"] == ["MARKET_DAILY"] and fields["baseVersion"]["enum"] == [0]
        assert DAYS[-12] in prompt and "holdoutDays" in prompt
        assert obs.MISSED not in prompt and obs.FLOWS in prompt and OLD not in prompt
        return choose(True, baseVersion=int(len(calls) == 1))

    plan = daily_python.prepare(jobs, DAILY, invoke)
    assert len(calls) == 2
    assert plan["directionCheck"]["attempts"] == 2
    assert plan["discoveryPlan"]["offered"] == [card(True)]
    assert plan["researchStart"] == "2026-09-12" and plan["capital"] == 100000
    assert "dynamicParent" not in plan
    revision(jobs, "2026-12-19", direction=plan["direction"], dynamicParent=None)
    with jobs.lab.db() as db:
        assert not discovery.due(db, CUTOFF)


@pytest.mark.parametrize(
    "extra",
    [
        {"personalStudy": True},
        {"researchOnly": True},
        {"dynamicParent": {"job": 1}},
        {"dailyPython": False},
        {},
    ],
)
def test_preserves_existing_routes_and_no_data_fallback(jobs, monkeypatch, extra):
    revision(jobs, "2026-12-18")

    def discover(*_):
        assert not extra
        return []

    monkeypatch.setattr(obs, "discover", discover)
    assert (
        discovery.propose(jobs, {**DAILY, **extra}, CUTOFF, {"MARKET_DAILY": {"start": "2026-09-12"}}, None, None)
        is None
    )


def test_rejects_unrelated_direction_and_cosmetic_rewrite(jobs):
    revision(jobs, "2026-12-18")
    with pytest.raises(ValueError, match="线索"):
        daily_python.prepare(jobs, DAILY, lambda *_: choose(mechanism="信息优势"))
    plan = daily_python.prepare(jobs, DAILY, lambda *_: choose())
    bad = candidate().model_copy(update={"code": "# 换个标题\n" + OLD})
    with pytest.raises(ValueError, match="源码重复"):
        cross_protocol.author_dynamic(lambda *_: bad, plan, plan["researchStart"], 12)
    assert "control" in discovery.problem(
        candidate().model_copy(update={"code": candidate().code.replace('ctx["control"]', 'r["control"]')}), plan
    )
    assert "prior_flows" in discovery.problem(
        candidate().model_copy(update={"code": candidate().code + '\n    r.get("prior_flows")'}), plan
    )
    attempts = iter([candidate("other"), candidate()])
    program = cross_protocol.author_dynamic(lambda *_: next(attempts), plan, plan["researchStart"], 12)
    assert program.code == candidate().code


def test_frozen_plan_and_public_report(jobs):
    plan = prepare(jobs)
    job = jobs.submit(plan)["jobId"]
    assert discovery.public(plan)["frozenAt"] is None
    program = cross_protocol.author_dynamic(lambda *_: candidate(), plan, DAYS[0], 12)
    cross_job.persist_programs(jobs, job, plan, [program])
    with jobs.lab.db() as db:
        saved = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (job,)).fetchone()[0])
    discovery.verify(saved, cross_protocol.DynamicProgram.model_validate(saved["programs"][0]))
    report = cross_job.reports(jobs, job)[0]["discoveryPlan"]
    assert report["source"] == card() and report["frozenAt"] and len(report["fingerprint"]) == 12
    assert "priorPrograms" not in report
    assert report["window"]["developmentEnd"] == DAYS[-13] and report["window"]["holdoutStart"] == DAYS[-12]
    discovery.check_window(saved, DAYS)
    with pytest.raises(ValueError, match="交易日"):
        discovery.check_window(saved, DAYS[:5] + DAYS[6:])
    with pytest.raises(ValueError, match="交易区间"):
        discovery.validate(saved, program.model_copy(update={"holdoutDays": 13}))
    saved["direction"]["comparison"] = "修改对照"
    with pytest.raises(ValueError, match="冻结后"):
        discovery.verify(saved, program)
    saved["researchSource"]["detail"] = "事后更换证据"
    with pytest.raises(ValueError, match="冻结记录"):
        discovery.verify(saved, program)


def sample(delta=0.01):
    leg = {"fees": 5, "fills": 1, "staleMarks": 0, "unresolvedActionDays": 0, "missingRaw": 0}
    order = {"at": "2026-11-20", "price": 20, "fee": 5, "quantity": 100, "side": "BUY", "action": "成交"}
    return {
        "start": "2026-11-19",
        "end": "2026-11-27",
        "days": 7,
        "capital": 100000,
        "strategy": dict(leg, net=delta),
        "control": dict(leg, net=0),
        "orders": [dict(order, code="A")],
        "controlOrders": [dict(order, code="B")],
        "openingGaps": {},
        "unresolved": [],
        "actionErrors": {},
    }


@pytest.mark.parametrize("problem", ["fees", "same", "none", "unavailable", "shortfall"])
def test_real_fills_and_net_result(jobs, problem):
    plan = prepare(jobs)
    discovery.freeze(plan)
    hold = sample(-0.002)
    row = {"dailyExecution": {"development": sample(), "holdout": hold}}
    if problem == "fees":
        hold["strategy"]["fees"] = 6
    elif problem == "same":
        hold["controlOrders"] = hold["orders"]
    elif problem == "none":
        hold["strategy"]["fills"] = 0
    elif problem == "unavailable":
        row["dailyExecution"]["unavailableDates"] = {"2026-11-21": "missing"}
    discovery.attach(plan, row)
    test = row["discoveryTest"]
    if problem == "shortfall":
        assert test["development"]["met"] and test["development"]["netGap"] == 1000
        assert not test["holdout"]["met"] and test["holdout"]["netGap"] == -200
    else:
        assert test["holdout"]["reason"] and "met" not in test["holdout"]


def test_daily_input_rejects_cross_day_state_and_allows_corrected_source(jobs):
    plan = prepare(jobs)
    good = candidate()
    clock = "_clocks = {}\n" + good.code.replace(
        'if ctx["control"]:', '_clocks[ctx["control"]] = 1\n    if ctx["control"]:'
    )
    bad = good.model_copy(update={"code": clock})
    assert "跨日" in discovery.archived_issue({**plan, "programs": [{"code": clock}]})
    assert not discovery.archived_issue({"programs": [{"code": clock}]})
    prompts = []

    def invoke(_, prompt):
        prompts.append(prompt)
        return bad if len(prompts) == 1 else good

    result = cross_protocol.author_dynamic(invoke, plan, DAYS[0], 12)
    assert result.code == good.code and len(prompts) == 2
    assert "跨日" in prompts[1] and DAYS[-12] in prompts[1]
    for code in (
        good.code.replace("(ctx)", "(ctx, cache={})"),
        good.code + "\n    global days",
        good.code + "\n    decide.days=1",
    ):
        assert discovery.problem(good.model_copy(update={"code": code}), plan)


def test_stale_index_or_short_window_does_not_reserve_the_research_slot(jobs):
    revision(jobs, "2026-12-18")
    assert discovery.window(DAYS[:21]) is None
    jobs.lab.index_store.research_prices = lambda *_: {
        discovery.BENCHMARK: {d: (1, 1, "NONE", 1) for d in DAYS[:-1]}
    }
    assert (
        discovery.propose(jobs, DAILY, CUTOFF, {"MARKET_DAILY": {"start": DAYS[0], "end": DAYS[-1]}}, None, None)
        is None
    )


def test_rights_gaps_explained_per_leg_in_old_archives():
    hold = sample()
    hold["control"]["unresolvedActionDays"] = 1
    row = {
        "discoveryTest": {"development": {"met": True}, "holdout": {"reason": "资料不完整"}},
        "dailyExecution": {"development": sample(), "holdout": hold},
    }
    discovery.annotate(row)
    assert row["discoveryTest"] == {"development": {"met": True}, "holdout": {"reason": "对照权益未核清"}}


@pytest.fixture
def replay(monkeypatch):
    panel = SimpleNamespace(days=DAYS)
    monkeypatch.setattr(cross_job, "CrossPanel", lambda *_: panel)
    monkeypatch.setattr(cross_job.cross_environment, "archive", lambda *_: None)
    monkeypatch.setattr(cross_job, "image_id", lambda: "test")
    monkeypatch.setattr(cross_job, "PythonStrategy", lambda *_: nullcontext())
    monkeypatch.setattr(cross_job, "selection_record", lambda *_: {})
    monkeypatch.setattr(cross_mechanism_study, "verify_dates", lambda *_: None)


def test_daily_replay_archives_verified_empty_dates_without_guessing_at_missing_events(jobs, monkeypatch, replay):
    plan = prepare(jobs)
    job = jobs.submit(plan)["jobId"]

    def evaluate(panel, program, runtime, capital, selection, *, action_review):
        tape = action_review.tape
        tape.rights["A"] = []
        monkeypatch.setattr(tape, "full_history", lambda *_: None)
        monkeypatch.setattr(tape, "actions", lambda code, d: [] if d == DAYS[0] else None)
        assert action_review("A", DAYS[0]) == []
        assert action_review("A", DAYS[1]) is None
        assert action_review("A", DAYS[1]) is None
        hold = sample()
        hold["control"]["unresolvedActionDays"] = 1
        return {}, {}, {"development": sample(), "holdout": hold}

    monkeypatch.setattr(cross_job.cross_managed, "evaluate", evaluate)
    monkeypatch.setattr(cross_job, "review_batch", lambda *args, **kwargs: {})
    cross_job.run(jobs, job, plan, lambda *_: candidate(), None)
    with jobs.lab.db() as db:
        data = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()[0])
    [row] = data["studies"].values()
    assert row["actionReview"] == {
        "confirmed": {DAYS[0] + "/A": {"source": "ARCHIVE"}},
        "unresolved": [DAYS[1] + "/A"],
    }
    assert row["discoveryTest"]["holdout"] == {"reason": "对照权益未核清"}
    [report] = cross_job.reports(jobs, job)[0]["studies"]
    assert "actionReview" not in report and report["actionCoverage"] == {"confirmed": 1, "unresolved": 1}


def test_flow_runs_fixed_screen_with_chosen_capital_and_blocks_incomplete_comparison(jobs, monkeypatch, replay):
    plan = prepare(jobs, True)
    job = jobs.submit(plan)["jobId"]

    def evaluate(panel, program, runtime, capital, selection, key, end, fill, *, freeze_inputs):
        assert key == "inflow" and program.cadence == "DAILY" and capital == 100000
        assert program.screen == cross_mechanisms.programs()["inflow"].screen
        assert fill and freeze_inputs and plan["discoveryLock"]
        hold = sample()
        hold["openingGaps"] = {"A": "missing"}
        return (
            {},
            {"distinctDecisions": 2, "sessionsWithTargets": 2},
            {"development": sample(), "holdout": hold},
            {"mechanism": key},
        )

    monkeypatch.setattr(cross_mechanism_study, "evaluate", evaluate)

    def review(_, studies, **kwargs):
        [row] = studies.values()
        test = row["discoveryTest"]
        assert "execution" in row and test["development"]["met"] and "reason" in test["holdout"]
        return {row["family"]: SimpleNamespace(reason="观察", observe=True)}

    monkeypatch.setattr(cross_job, "review_batch", review)
    cross_job.run(jobs, job, plan, lambda *_: candidate("prior_flows"), None)
    with jobs.lab.db() as db:
        data = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()[0])
    [row] = data["studies"].values()
    assert not row["versions"] and "尚未完整核验" in row["tierReasons"][0]
