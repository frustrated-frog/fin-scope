from datetime import datetime
import json

from finscope_market_data.paper import existing_strategy_forward as forward
from finscope_market_data.paper.engine import Rule, SHANGHAI, minimum_hold_ready
from finscope_market_data.paper.lab import PaperLab


def test_two_session_minimum_counts_actual_market_sessions():
    position = {"lots": [["2026-12-04", 200]]}
    friday = datetime(2026, 12, 4).date()
    monday = datetime(2026, 12, 7).date()
    tuesday = datetime(2026, 12, 8).date()
    assert not minimum_hold_ready(position, friday, 2)
    assert not minimum_hold_ready(position, monday, 2)
    assert minimum_hold_ready(position, tuesday, 2)


def test_enrollment_is_atomic_idempotent_and_funds_same_timestamp(tmp_path, monkeypatch):
    t = datetime(2026, 12, 5, 0, 1, tzinfo=SHANGHAI)
    lab = PaperLab(tmp_path / "paper-trading.db", lambda: None)
    rule = Rule(name="动量", hypothesis="原始动量检验", terms=[dict(feature="momentum", window=12, weight=1)],
                entry=.8, exit=.1, slots=4)
    program = dict(family="QUALITY", name="价值＋质量", hypothesis="同池质量排序",
                   falsifier="留出段相对组合没有改善", originalMethod="低市净率原排名",
                   adaptation="每月原持股和配重", controlDescription="同池仅按价值分",
                   cadence="MONTHLY", start="2026-06-01", holdoutDays=60,
                   code="def decide(ctx):\n    return 0 if ctx['control'] else (roe[c]+growth[c])/2")
    with lab.db() as db:
        lab.jobs.schema(db)
        spec = dict(pool="WATCHLIST", source="原名单", origin="原策略", codes=["600001"], capital=10000., rule=rule.model_dump())
        db.execute("INSERT INTO paper_version VALUES(1,'source',?,'{}',?)", (json.dumps(spec), t.isoformat()))
        db.execute("INSERT INTO paper_job(id,state,request,created) VALUES(25,'DONE',?,?)",
                   (json.dumps(dict(programs=[program])), t.isoformat()))
        db.execute("INSERT INTO paper_walk_result VALUES(25,?)",
                   (json.dumps(dict(image="sha256:"+"a"*64, studies={"QUALITY":{"funding":{"amount":1000000}}})),))
    evidence = {"existing-strategy-1-study.json": dict(start="2026-11-25", end="2026-12-03",
                  arms={"原规则": {}, "最短持有": {}}),
                "existing-strategy-QUALITY-study.json": dict(start="2026-09-03", end="2026-12-03",
                  arms={"仅 ROE": {"strategy": {"net": .01}, "control": {"net": -.03}}}, unavailableDates={})}
    monkeypatch.setattr(forward, "get", lambda path: evidence.get(path.name))
    result = forward.register(lab, t)
    assert result == forward.register(lab, t)
    with lab.db() as db:
        rows = db.execute("SELECT started,book FROM paper_account ORDER BY id").fetchall()
        assert len(rows) == 3
        assert {r["started"] for r in rows} == {t.isoformat()}
        momentum = json.loads(rows[0]["book"])
        assert momentum["control"]["equity"] == momentum["equity"] == 10000
        assert all(json.loads(r["book"])["equity"] == 1000000 for r in rows[1:])
        assert forward.momentum_status(db)["commonCloses"] == 0
        assert db.execute("SELECT count(*) FROM paper_point").fetchone()[0] == 0


def test_capital_comparison_is_independent_and_keeps_the_original_rule(tmp_path):
    lab = PaperLab(tmp_path / "paper-trading.db", lambda: None)
    t = datetime(2026, 12, 7, 20, tzinfo=SHANGHAI)
    rule = Rule(name="动量", hypothesis="原始动量检验", terms=[dict(feature="momentum", window=12, weight=1)],
                entry=.8, exit=.1, slots=4)
    original = dict(pool="WATCHLIST", source="原名单", origin="原策略", codes=["600001"], capital=10000., rule=rule.model_dump())
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'original',?,'{}',?)", (json.dumps(original), t.isoformat()))
        lab.open_account(db, 1, lab.spec(db, 1), started=t.isoformat())
        original_book = db.execute("SELECT book FROM paper_account WHERE id=1").fetchone()[0]
    arms = forward.register_capital(lab, t)
    assert arms == forward.register_capital(lab, t)
    with lab.db() as db:
        assert db.execute("SELECT book FROM paper_account WHERE id=1").fetchone()[0] == original_book
        summary = forward.capital_status(db)
        assert summary["closes"] == 0
        assert [a["started"] for a in summary["arms"]] == [t.isoformat(), t.isoformat()]
        for arm in arms:
            spec, _ = forward.version(db, arm["id"])
            assert spec["rule"] == original["rule"]
            book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (arm["id"],)).fetchone()[0])
            assert book["cash"] == arm["capital"] and not book["positions"]
