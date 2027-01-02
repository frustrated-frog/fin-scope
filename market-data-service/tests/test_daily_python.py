from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import daily_python
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.research import Program

NOW = datetime.fromisoformat("2026-12-03T20:01:00+08:00")


def test_evening_counts_are_by_schedule_even_when_replaying_an_older_interval(tmp_path):
    jobs = PaperLab(tmp_path / "paper.db", None).jobs
    daily_python.queue(jobs, NOW)
    for key, state in (("daily-managed-leader", "FAILED"), ("daily-managed-revision", "DONE"),
                       ("daily-mechanism-revision", "WAITING_DATA"), ("verified-replay", "DONE")):
        job = jobs.submit({"researchDate": "2026-11-30"}, key + ":2026-12-03")
        jobs.update(job["jobId"], state, "test")
    with jobs.lab.db() as db:
        assert daily_python.latest_batch(db) == dict(day="2026-12-03", total=4, failed=1, completed=1, waiting=1)


@pytest.mark.parametrize("state", ["FAILED", "WAITING_DATA"])
def test_unavailable_regular_study_does_not_block_other_research(tmp_path, monkeypatch, state):
    from finscope_market_data.paper import cross_revision

    jobs = PaperLab(tmp_path / "paper.db", None).jobs
    job = daily_python.queue(jobs, NOW)
    jobs.update(job["jobId"], state, "unavailable")
    monkeypatch.setattr(daily_python, "queue_revision", lambda *a, **kw: None)
    monkeypatch.setattr(cross_revision, "queue", lambda *_: {"jobId": 42})
    assert daily_python.queue(jobs, NOW) == {"jobId": 42}


def test_daily_job_uses_one_dated_key_and_feedback_never_reads_future(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    assert daily_python.queue(lab.jobs, NOW.replace(hour=10)) is None
    first = daily_python.queue(lab.jobs, NOW)
    assert daily_python.queue(lab.jobs, NOW + timedelta(minutes=5)) == first
    with lab.db() as db:
        job = json.loads(db.execute("SELECT request FROM paper_job").fetchone()[0])
        assert job["researchCutoff"] == "2026-12-03T15:00:00+08:00"
        db.execute("INSERT INTO paper_version VALUES(1,'base',?,?,?)",
                   (json.dumps({"capital": 10000, "rule": {"name": "测试"}}), "{}", "2026-12-01"))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(1,'2026-12-01','{}','RUNNING')")
        for day, fee in (("03", 5), ("04", 200)):
            db.execute("INSERT INTO paper_point VALUES(1,?,?)", (
                f"2026-12-{day}T15:00:00+08:00", json.dumps({
                    "at": f"2026-12-{day}T15:00:00+08:00", "equity": 10000,
                    "events": [dict(action="成交", fee=fee), dict(action="未成交", reason="不足一手")],
                })))
        [row] = daily_python.feedback(db, NOW)
    assert row["fees"] == 5 and row["unfilled"] == [("不足一手", 1)]


def test_dual_capital_uses_frozen_code_and_allows_useful_negative_evidence(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    request = dict(
        dailyPython=True, researchDate="2026-12-03", capital=10000, origin="独立实验",
        pool="COHORT", source="登记研究池", codes=["600000"], autoStart=False,
        direction={"hypothesis": "短期价格压力"}, researchSource={}, researchFeedback=[],
    )
    job = lab.jobs.submit(request)["jobId"]
    program = Program(name="价格压力", hypothesis="临时性卖压随后回归", factor="盘中偏离", code="def decide(ctx): pass")
    days = ["2026-12-01", "2026-12-02", "2026-12-03"]

    def outcome(cap):
        return dict(curve=[{"at": day+"T15:00:00+08:00", "equity": cap*.98} for day in days],
                    fees=12., fills=2, trades=[dict(side="BUY"),dict(side="SELL")], information={})

    def simulate(panel, candidate, image, cap, **kw):
        assert candidate.code == program.code and cap == 100000 and kw["validation_start"] == days[0]
        return outcome(cap)

    daily_python.archive(lab.jobs, job, request, program, "sha256:"+"a"*64, "b"*64, outcome(10000),
                         {}, days[0], simulate)
    [report] = daily_python.reports(lab.jobs)
    assert [v["capital"] for v in report["versions"]] == [10000, 100000]
    assert all(v["lifecycle"] == "RUNNING" for v in report["versions"])
    assert all(r["net"] < 0 and r["benchmark"] is None for r in report["pair"])
    with lab.db() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_point").fetchone()[0] == 0


def test_forward_pair_waits_for_common_valued_close(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    versions = [dict(id=1, started="2026-12-03", capital=10000),
                dict(id=2, started="2026-12-03", capital=100000)]

    def index_history(code, through, count):
        assert through == "2026-12-04"
        return [SimpleNamespace(trade_date=day, close=close, is_complete=True, volume=1)
                for day, close in (("2026-12-02", 4000), ("2026-12-04", 4040))]

    with lab.db() as db:
        assert daily_python.forward_pair(db, versions, None) == []
        for version, day, equity, stale in (
            (1, "2026-12-03", 10100, []), (2, "2026-12-03", 107000, ["600000"]),
            (1, "2026-12-04", 10300, []), (2, "2026-12-04", 101500, []),
            (1, "2026-12-07", 11200, []),
        ):
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (
                version, day + "T15:00:00+08:00",
                json.dumps(dict(equity=equity, stale=stale, holdings={"600000": 100})),
            ))
        rows = daily_python.forward_pair(db, versions, SimpleNamespace(daily_history_as_of=index_history))

    assert [(row["id"], row["day"], row["days"]) for row in rows] == [(1, "2026-12-04", 1), (2, "2026-12-04", 1)]
    assert [row["net"] for row in rows] == pytest.approx([.03, .015])
    assert [row["excess"] for row in rows] == pytest.approx([.02, .005])


def test_public_materials_are_dated_and_limited_to_primary_pages():
    def query(schema, prompt, *, public_search):
        assert public_search and str(NOW.date()) in prompt
        return schema(results=[
            dict(title="预印本", url="https://arxiv.org/abs/2210.12345v1", published="2022-10-22", idea="检验交易成本"),
            dict(title="以后发布", url="https://github.com/research/future", published="2027-01-01", idea="开盘滑点"),
            dict(title="转链", url="https://arxiv.org.example.org/abs/2210.12345", published="2022-10-22", idea="微结构"),
        ])

    [source] = daily_python.discover_public(query, NOW.date())
    assert source["id"] == "public-1" and source["published"] == "2022-10-22"


def test_iteration_reports_frozen_rules_control_at_the_same_close(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    day = str(NOW.date())
    summary = daily_python.experiment_summary(lab, dict(curve=[
        dict(at=day+"T15:00:00+08:00", equity=10400, control=10100),
        dict(at=day+"T15:05:00+08:00", equity=12000, control=10000),
    ], fees=5, fills=1, trades=[]), 10000)
    assert summary["net"] == pytest.approx(.04)
    assert summary["parentNet"] == pytest.approx(.01)
    assert summary["improvement"] == pytest.approx(.03)


def test_new_strategy_uses_its_capital_for_research_and_single_forward_book(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    request = dict(dailyPython=True, strategyCapital=True, researchDate="2026-12-03",
                   capital=2_300_000, funding={"amount": 2_300_000, "reason": "按组合权重"},
                   origin="独立实验", pool="COHORT", source="登记研究池", codes=["600000"],
                   autoStart=False, direction={}, researchSource={}, researchFeedback=[],
                   directionCheck=dict(attempts=2, corrections=["sourceId 未在本轮来源清单中"]))
    job = lab.jobs.submit(request)["jobId"]
    program = Program(name="研究策略", hypothesis="可复核的测试假设", factor="测试因子", code="def decide(ctx): pass")
    days = ["2026-12-01", "2026-12-02", "2026-12-03"]
    outcome = dict(curve=[{"at": day + "T15:00:00+08:00", "equity": 2_250_000} for day in days],
                   fees=12., fills=2, trades=[dict(side="BUY"), dict(side="SELL")], information={})

    def unexpected(*args, **kwargs):
        pytest.fail("新策略不应附加固定本金的第二次模拟")

    daily_python.archive(lab.jobs, job, request, program, "sha256:" + "a" * 64, "b" * 64, outcome,
                         {}, days[0], unexpected)
    [report] = daily_python.reports(lab.jobs)
    [version] = report["versions"]
    assert report["directionCheck"] == request["directionCheck"]
    assert version["capital"] == 2_300_000 and version["lifecycle"] == "RUNNING"
    with lab.db() as db:
        assert json.loads(db.execute("SELECT book FROM paper_account").fetchone()[0])["cash"] == 2_300_000


def test_direction_freezes_model_selected_capital_before_research(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    day = NOW.date().isoformat()
    monkeypatch.setattr(daily_python, "pools", lambda *_: {"COHORT": {
        "codes": ["600000"], "start": "2026-09-01", "knownAt": "2026-09-01",
    }})
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])

    def invoke(schema, _):
        return schema(mechanism="行为偏差", sourceId="qlib", pool="COHORT",
                      hypothesis="研究价格调整后的独立回归信号", falsifier="如对照持续领先则否定",
                      comparison="对照同池等权方案", baseVersion=0,
                      funding={"capital": 1_350_000, "reason": "按整手权重预算"})

    request = dict(researchDate=day, researchCutoff=day + "T15:00:00+08:00",
                   strategyCapital=True, capital=1_000_000)
    draft = daily_python.prepare(lab.jobs, request, invoke)
    assert draft["capital"] == draft["funding"]["amount"] == 1_350_000


@pytest.mark.parametrize("case,expected_calls", [
    ("boundary", 1), ("repair", 2), ("mixed_errors", 1), ("invalid_rewrite", 2),
])
def test_direction_text_limits_through_codex_transport(monkeypatch, case, expected_calls):
    from pydantic import ValidationError
    from finscope_market_data.paper import research

    plan = dict(mechanism="行为偏差", sourceId="qlib", pool="COHORT", baseVersion=0,
                hypothesis="同一股票池检验反转延续性", falsifier="费用后不优于等权组合则否定",
                comparison="同" * (400 if case == "boundary" else 401),
                funding={"capital": 123000, "reason": "整手所需本金"})
    if case == "mixed_errors":
        plan["pool"] = "INVALID"
    calls = []

    def run(args, *, cwd, input, **kwargs):
        schema = json.loads((cwd / "schema.json").read_text())
        calls.append(schema["title"])
        if schema["title"] == "Direction":
            field = schema["properties"]["comparison"]
            assert "maxLength=400" in field["description"] and "minLength=8" in field["description"]
            assert "maxLength" not in field
            reply = plan
        else:
            assert schema["title"] == "CondensedText" and "400" in input and plan["comparison"] in input
            assert plan["hypothesis"] not in input
            reply = {"text": "短" if case == "invalid_rewrite" else "同池同本金比较扣费收益"}
        (cwd / "answer").write_text(json.dumps(reply, ensure_ascii=False))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(research.shutil, "which", lambda _: "/test/codex")
    monkeypatch.setattr(research.subprocess, "run", run)
    if case in ("mixed_errors", "invalid_rewrite"):
        with pytest.raises(ValidationError):
            research.invoke(daily_python.Direction, "研究")
    else:
        result = research.invoke(daily_python.Direction, "研究").model_dump()
        assert result == {**plan, "comparison": plan["comparison"] if case == "boundary" else "同池同本金比较扣费收益"}
    assert len(calls) == expected_calls


def test_full_market_direction_works_without_static_pool(tmp_path, monkeypatch):
    from finscope_market_data.paper import cross_job
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    monkeypatch.setattr(daily_python, "pools", lambda *_: {})
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: ("2026-03-02", "2026-12-09"))
    def invoke(schema, _):
        return schema(mechanism="资金行为", sourceId="qlib", pool="MARKET_MINUTE",
                      hypothesis="全市场日频初筛后检验尾盘成交集中度",
                      falsifier="扣费后持续落后同池对照", comparison="同一名单仅去掉分钟排序",
                      baseVersion=0, funding=dict(capital=200000, reason="整手预算"))
    request = dict(researchDate="2026-12-09", researchCutoff="2026-12-09T15:00:00+08:00")
    result = daily_python.prepare(lab.jobs, request, invoke)
    assert result["dynamicUniverse"] and result["crossSection"] and result["fillRaw"]
    assert result["capital"] == 200000 and "codes" not in result


def test_offered_direction_uses_current_catalog_and_repairs_only_once(tmp_path, monkeypatch):
    from finscope_market_data.paper import cross_job, research

    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        lab.jobs.schema(db)
        prior = dict(dailyPython=True, researchDate="2026-12-02", direction=dict(sourceId="observed-missed"))
        db.execute("INSERT INTO paper_job(state,request,created) VALUES('DONE',?,'2026-12-02')", (json.dumps(prior),))
    monkeypatch.setattr(daily_python, "pools", lambda *_: {
        "GEM": dict(codes=["300001"], start="2026-09-01", knownAt="2026-09-01"),
    })
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: ("2026-11-29", "2026-12-03"))
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])
    calls = []

    def run(args, *, cwd, input, **kwargs):
        schema = json.loads((cwd / "schema.json").read_text())
        calls.append(schema["title"])
        if schema["title"] == "Direction":
            props = schema["properties"]
            assert "observed-missed" in input and "observed-missed" not in props["sourceId"]["enum"]
            assert "qlib" in props["sourceId"]["enum"] and props["pool"]["enum"] == ["GEM"]
            assert props["baseVersion"]["enum"] == [0]
            if len(calls) == 2:
                assert "sourceId 未在本轮" in input
            reply = dict(mechanism="行为偏差", sourceId="observed-missed" if len(calls) == 1 else "qlib",
                         pool="GEM", baseVersion=0, hypothesis="同一股票池检验反转延续性",
                         falsifier="费用后不优于等权组合则否定", comparison="同" * (401 if len(calls) == 2 else 8),
                         funding=dict(capital=132000, reason="按整手权重预算"))
        else:
            assert schema["title"] == "CondensedText" and "observed-missed" not in input
            reply = dict(text="同池同本金比较扣费收益")
        (cwd / "answer").write_text(json.dumps(reply))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(research.shutil, "which", lambda _: "/test/codex")
    monkeypatch.setattr(research.subprocess, "run", run)
    request = dict(dailyPython=True, strategyCapital=True, researchDate="2026-12-03",
                   researchCutoff="2026-12-03T15:00:00+08:00")
    result = daily_python.prepare(lab.jobs, request, research.invoke)
    assert calls == ["Direction", "Direction", "CondensedText"]
    assert result["directionCheck"] == dict(attempts=2, corrections=["sourceId 未在本轮来源清单中"])
    assert result["researchSource"]["id"] == "qlib" and result["direction"]["pool"] == "GEM"
    assert result["capital"] == 132000 and result["codes"] == ["300001"]
    assert "direction" not in request and "directionCheck" not in request


@pytest.mark.parametrize("change,reason", [
    (dict(sourceId="untrusted-text"), "sourceId"),
    (dict(pool="UNKNOWN"), "pool"),
    (dict(pool="DISCOVERY"), "pool"),
    (dict(baseVersion=21), "同池"),
    (dict(pool="GEM", baseVersion=20), "同池"),
    (dict(sourceId="dynamic-study-9", baseVersion=20), "独立迭代"),
    (dict(sourceId="dynamic-study-9", pool="GEM"), "独立迭代"),
])
def test_incompatible_choices_are_never_silently_replaced(change, reason):
    calls = []

    def invoke(schema, prompt):
        properties = schema.model_json_schema()["properties"]
        assert properties["baseVersion"]["enum"] == [0, 20]
        calls.append(prompt)
        fields = dict(mechanism="资金行为", sourceId="qlib", pool="MARKET_DAILY", baseVersion=0,
                      hypothesis="全市场观察价格修复的差异", falsifier="同池扣费后不优于对照",
                      comparison="对照相同持有期的等权组合", funding=dict(capital=None, reason="默认本金"))
        return schema(**{**fields, **change})

    with pytest.raises(ValueError, match=reason) as exc:
        daily_python.choose_direction(invoke, "研究", [dict(id="qlib"), dict(id="dynamic-study-9")],
                                      ["MARKET_DAILY", "GEM"], {20: "MARKET_DAILY"},
                                      {"dynamic-study-9": dict(pool="MARKET_DAILY")})
    assert len(calls) == 2 and reason in calls[1]
    assert "untrusted-text" not in str(exc.value) + calls[1]


@pytest.mark.parametrize("failure", ["transport", "funding"])
def test_direction_does_not_retry_transport_or_unrelated_field_failures(failure):
    from pydantic import ValidationError

    calls = []

    def invoke(schema, prompt):
        calls.append(prompt)
        if failure == "transport":
            raise RuntimeError("连接失败")
        return schema(mechanism="资金行为", sourceId="qlib", pool="INVALID", baseVersion=0,
                      hypothesis="全市场观察价格修复的差异", falsifier="同池扣费后不优于对照",
                      comparison="对照相同持有期的等权组合", funding=dict(capital=-1, reason="本金"))

    with pytest.raises(RuntimeError if failure == "transport" else ValidationError):
        daily_python.choose_direction(invoke, "研究", [dict(id="qlib")], ["GEM"], {}, {})
    assert len(calls) == 1


def test_static_revision_keeps_frozen_pool_and_budget_after_correction(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        lab.jobs.schema(db)
        spec = dict(pool="COHORT", codes=["300001"], capital=250000,
                    rule=dict(name="原版", hypothesis="原组合"))
        for version, known in enumerate(["2026-09-01", None, "2026-12-04"], 1):
            old = dict(universe=dict(label="GEM", knownAt=known), funding=dict(amount=250000))
            db.execute("INSERT INTO paper_version VALUES(?,?,?,?,'2026-12-01')",
                       (version, str(version), json.dumps(spec), json.dumps(dict(dailyResearch=old))))
    monkeypatch.setattr(daily_python, "pools", lambda *_: {
        pool: dict(codes=["600001"], start="2026-11-01", knownAt="2026-11-01") for pool in ("GEM", "COHORT")
    })
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])
    calls = []

    def invoke(schema, prompt):
        assert schema.model_json_schema()["properties"]["baseVersion"]["enum"] == [0, 1]
        calls.append(prompt)
        return schema(mechanism="资金行为", sourceId="qlib", pool="COHORT" if len(calls) == 1 else "GEM",
                      hypothesis="仅调整持有期以检验反转", falsifier="同池扣费后不优于对照",
                      comparison="对照原组合的持有期", baseVersion=1, funding=dict(capital=800000, reason="新本金"))

    plan = daily_python.prepare(lab.jobs, dict(strategyCapital=True, researchDate="2026-12-03",
                                               researchCutoff="2026-12-03T15:00:00+08:00"), invoke)
    assert len(calls) == 2 and plan["direction"]["pool"] == plan["universe"]["label"] == "GEM"
    assert plan["capital"] == plan["funding"]["amount"] == plan["direction"]["funding"]["capital"] == 250000
    assert plan["codes"] == ["300001"] and plan["universe"]["knownAt"] == "2026-09-01"
