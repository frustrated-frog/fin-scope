from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import daily_python
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.research import Program

NOW = datetime.fromisoformat("2026-12-03T20:01:00+08:00")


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
