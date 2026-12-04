from contextlib import nullcontext
from datetime import date
import json

from finscope_market_data.paper import cross_job
from finscope_market_data.paper.cross_protocol import BRIEFS, CrossProgram
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.research import Program


def test_campaign_saves_exploration_and_opens_only_reviewed_arms(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    programs = [CrossProgram(family=family, name=family, hypothesis="一个可检验的假设",
                             falsifier="检验落后时证伪", originalMethod="阅读原文定义",
                             adaptation="对财务字段做适配", controlDescription="同股池和仓位",
                             cadence="WEEKLY", start=date(2026, 6, 1), holdoutDays=20,
                             code=f"# {family}\ndef decide(ctx): return {{}}") for family in BRIEFS]
    assert cross_job.enqueue(lab.jobs, "2026-12-03", programs) == cross_job.enqueue(lab.jobs, "2026-12-03", programs)
    monkeypatch.setattr(cross_job, "CrossPanel", lambda *_: object())
    monkeypatch.setattr(cross_job, "image_id", lambda: "sha256:" + "a"*64)
    monkeypatch.setattr(cross_job, "PythonStrategy", lambda *_: nullcontext())
    monkeypatch.setattr(cross_job.cross_screen, "evaluate", lambda *_: ({"net": .01}, {
        "net": -.02, "baseline": -.03, "distinctDecisions": 2, "sessionsWithTargets": 2,
    }))

    def invoke(schema, _):
        return schema(decisions=[dict(family=f, observe=f == "QUALITY", reason="同条件对照仍值得前向验证") for f in BRIEFS])

    ident = 1
    with lab.db() as db:
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (ident,)).fetchone()[0])
    request.pop("strategyCapital")  # Saved campaigns created before flexible capital.
    cross_job.run(lab.jobs, ident, request, invoke, Program)
    [campaign] = cross_job.reports(lab.jobs)
    assert campaign["state"] == "DONE"
    assert len(campaign["studies"]) == 5
    assert [s["family"] for s in campaign["studies"] if s["versions"]] == ["QUALITY"]
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM paper_account").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0
