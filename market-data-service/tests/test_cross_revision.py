import json
from datetime import datetime

import pytest

from finscope_market_data.paper import cross_job, cross_protocol, daily_python
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.research import Program

CUTOFF = "2026-12-10T15:00:00+08:00"


def fixture(lab, *, published=True):
    program = dict(name="行业相对质量", family="QUALITY", hypothesis="行业内质量分组", falsifier="费用后落后对照",
                   originalMethod="行业内质量分组", adaptation="经营现金收益率", controlDescription="使用同一组候选",
                   cadence="DAILY", start="2026-08-03", holdoutDays=12, code="def decide(ctx): return {}",
                   screen=dict(filters=[], count=10, rankBy="roe", descending=True))
    request = dict(dynamicUniverse=True, crossSection=True, researchDate="2026-12-08", capital=200000,
                   programs=[program], direction=dict(pool="MARKET_DAILY"), researchOnly=not published)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("INSERT INTO paper_job(id,state,request,created) VALUES(1,'DONE',?,'2026-12-08')", (json.dumps(request),))
        versions = []
        if published:
            for version in (1, 2):
                control = version == 2
                versions.append(dict(id=version, control=control))
                spec = dict(capital=200000, rule=dict(name="原策略", code=program["code"], crossControl=control,
                                                       crossUniverseMode="MARKET_DAILY"))
                db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}','2026-12-08')",
                           (version, f"cross-section:1:{version}", json.dumps(spec)))
                db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,'2026-12-08','{}','RUNNING')", (version,))
                for day in ("09", "11"):
                    at = f"2026-12-{day}T15:00:00+08:00"
                    db.execute("INSERT INTO paper_point VALUES(?,?,?)",
                               (version, at, json.dumps(dict(at=at, equity=200100, events=[dict(action="成交", fee=5)]))))
        row = dict(name=program["name"], hypothesis=program["hypothesis"], selection=dict(mode="MARKET_DAILY"),
                   holdout=dict(end="2026-12-08"), review="换手过高", versions=versions)
        cross_job.save(db, 1, dict(studies=dict(QUALITY=row)))


def prepare(lab, monkeypatch, version=1, pool="MARKET_DAILY"):
    monkeypatch.setattr(daily_python, "pools", lambda *_: {})
    monkeypatch.setattr(daily_python, "discover_public", lambda *_: [])
    monkeypatch.setattr(cross_job, "observed_window", lambda *_: ("2026-03-02", "2026-12-09"))

    def invoke(schema, prompt):
        assert "换手过高" in prompt
        return schema(mechanism="资金行为", sourceId="qlib" if version else "dynamic-study-1", pool=pool,
                      hypothesis="延长持有期能减少换手和成本", falsifier="扣费后持续落后同池对照",
                      comparison="相同条件只调整持有期", baseVersion=version, funding=dict(capital=None, reason="默认本金"))
    return daily_python.prepare(lab.jobs, dict(researchDate="2026-12-10", researchCutoff=CUTOFF), invoke)


def author(request, *, changed):
    def invoke(schema, prompt):
        original = request["dynamicParent"]["program"]
        assert original["code"] in prompt and "换手过高" in prompt and "positionDetails" in prompt
        code = "def decide(ctx): return None" if changed else "# 仅改注释\n" + original["code"]
        return schema(**{**original, "code": code, "screen": dict(original["screen"], factors=[], industryRelative=False)})
    return cross_protocol.author_dynamic(invoke, request, "2026-08-03", 12)


def test_dynamic_parent_uses_only_known_main_account_and_publishes_independent_pair(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab)
    with lab.db() as db:
        assert daily_python.dynamic_revisions(db, datetime.fromisoformat("2026-12-08T15:00")) == ({}, {})
    for version, mode in [(2, "MARKET_DAILY"), (1, "MARKET_MINUTE")]:
        with pytest.raises(ValueError, match="同池"):
            prepare(lab, monkeypatch, version, mode)
    request = prepare(lab, monkeypatch)
    assert request["capital"] == request["funding"]["amount"] == 200000
    assert request["dynamicParent"]["forward"][0]["fees"] == 5
    assert request["dynamicParent"]["forward"][0]["through"] < CUTOFF
    with pytest.raises(ValueError, match="实际规则"):
        author(request, changed=False)
    child = author(request, changed=True)
    with lab.db() as db:
        row = dict(funding=request["funding"], selection=dict(mode="MARKET_DAILY"),
                   portfolioAware=True, revisionOf=dict(job=1, version=1))
        pair = cross_job.publish(lab.jobs, db, 3, child, "sha256:" + "a"*64, row, Program, paired=True)
        assert [v["id"] for v in pair] == [3, 4]
        for i in (3, 4):
            spec = lab.spec(db, i)
            assert spec.parent == 1 and spec.rule.crossPortfolioAware and spec.rule.crossTargetExecution
            assert spec.rule.crossControl == (i == 4)
            book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (i,)).fetchone()[0])
            assert book["cash"] == 200000 and "control" not in book and not book["positions"]
        assert db.execute("SELECT book FROM paper_account WHERE id=1").fetchone()[0] == "{}"
        assert db.execute("SELECT count(*) FROM paper_point WHERE id>2").fetchone()[0] == 0


def test_unpublished_study_can_be_revised_without_unlocking_paper_accounts(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    fixture(lab, published=False)
    request = prepare(lab, monkeypatch, 0)
    assert request["dynamicParent"]["job"] == 1 and request["researchOnly"]
    assert author(request, changed=True).screen.count == 10
