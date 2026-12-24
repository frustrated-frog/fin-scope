from datetime import datetime, timedelta
import json
from types import SimpleNamespace

from finscope_market_data.paper import decision_inputs, existing_strategy_forward as forward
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
        assert forward.capital_status(db, "2026-12-06") is None
        for arm in arms:
            spec, _ = forward.version(db, arm["id"])
            assert spec["rule"] == original["rule"]
            book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (arm["id"],)).fetchone()[0])
            assert book["cash"] == arm["capital"] and not book["positions"]
            for day in ("08", "09"):
                at = f"2026-12-{day}T15:00:00+08:00"
                point = dict(at=at, cash=10000, equity=10000, benchmark=10000, events=[], stale=[])
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (arm["id"], at, json.dumps(point)))
        dated = forward.capital_status(db, "2026-12-08")
        assert dated["day"] == dated["session"]["day"] == "2026-12-08" and dated["closes"] == 1
        assert "status" not in dated["arms"][0]
        assert forward.capital_status(db)["closes"] == 2


def test_momentum_uses_synchronous_control_at_selected_close_and_counts_missing_afternoons(tmp_path):
    lab = PaperLab(tmp_path / "paper-trading.db", lambda: None)
    sale = dict(action="成交", code="600001", side="SELL", price=10, fee=6, quantity=100)
    buy = {**sale, "side": "BUY", "fee": 5}
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(37,?,?,?,?)",
                   (forward.MOMENTUM_KEY, '{"capital":10000}', "{}", "2026-12-20"))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(37,'2026-12-20','{}','RUNNING')")

        def point(day, clock, main, control, trades, peer, **extra):
            at = f"2026-12-{day}T{clock}:00+08:00"
            row = dict(at=at, equity=main, control=control, events=trades, controlEvents=peer,
                       stale=[], benchmark=12000, **extra)
            db.execute("INSERT INTO paper_point VALUES(37,?,?)", (at, json.dumps(row)))

        point(21, "15:00", 9800, 9900, [buy], [sale])
        point(22, "13:50", 9800, 9900, [sale], [buy], missedBars=2)
        point(23, "15:00", 9500, 9750, [], [sale])
        point(24, "09:35", 9400, 9800, [], [buy])
        point(24, "15:00", 9350, 9850, [], [])
        point(25, "15:00", 9000, 9950, [buy], [sale])
        writes = db.total_changes
        assert forward.momentum_status(db, "2026-12-19") is None
        assert "缺少" in forward.momentum_status(db, "2026-12-22")["recent"]["unavailable"]
        report = forward.momentum_status(db, "2026-12-24")
        assert report["day"] == "2026-12-24" and report["commonCloses"] == 3
        assert (report["fills"], report["controlFills"]) == (2, 4)
        result = report["recent"]
        assert result["start"] == "2026-12-21" and result["benchmark"] is None
        assert result["coverage"] == dict(observed=4, expected=144, missingCloses=["2026-12-22"], stale=0)
        assert result["strategy"]["fills"] == 1 and result["control"]["fills"] == 3
        assert result["grossGap"] == -410 and result["feeSaving"] == 10 and result["pnlGap"] == -400
        assert "stocks" not in result and result["control"]["repurchases"] == 0
        assert db.total_changes == writes
        point(24, "10:35", 9400, 9800, [sale, buy, buy], [])
        assert forward.momentum_status(db, "2026-12-24")["recent"]["strategy"]["repurchases"] == 1
        db.execute("UPDATE paper_point SET point=json_set(point,'$.at','wrong') WHERE at LIKE '2026-12-24T10:35%'")
        assert "时间" in forward.momentum_status(db, "2026-12-24")["recent"]["unavailable"]
        db.execute("DELETE FROM paper_point WHERE at LIKE '2026-12-24T10:35%'")
        db.execute("UPDATE paper_point SET point=json_remove(point,'$.controlEvents') WHERE at LIKE '2026-12-22%'")
        assert "缺少同步" in forward.momentum_status(db, "2026-12-24")["recent"]["unavailable"]
        assert "缺少" in forward.momentum_status(db, "2026-12-25")["recent"]["unavailable"]


def test_capital_selection_uses_shared_prices_at_each_arms_own_exposure(tmp_path):
    lab = PaperLab(tmp_path / "paper-trading.db", lambda: None)
    start = datetime(2026, 12, 8, 9, 35, tzinfo=SHANGHAI)
    pool = ["600001", "600002"]
    with lab.db() as db:
        for step in range(3):
            at = start + timedelta(minutes=5*step)
            for version, cash, holdings in [(40, 9000, {"600001": 1000}), (41, 90000, {"600002": 10000})]:
                prices = (10., 10.) if step == 0 else (11., 10.)
                if step == 2 and version == 41:
                    prices = (11., 12.)
                windows = {code: [SimpleNamespace(observed_at=at, open=price, high=price, low=price, close=price, volume=1000)]
                           for code, price in zip(pool, prices)}
                events = [{"action": "成交", "fee": 5}] if step == 0 else []
                point = dict(at=at.isoformat(), equity=cash+sum(holdings.values()), cash=cash,
                             events=events, positionValues=holdings)
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (version, at.isoformat(), json.dumps(point)))
                db.execute("INSERT INTO paper_decision_input VALUES(?,?,?)",
                           (version, at.isoformat(), decision_inputs.encode(windows, pool, at, at)))
        session = forward.capital_session(db, [40, 41], pool)
    assert (session["common"], session["sameInput"], session["pricedIntervals"]) == (3, 2, 1)
    assert [a["selectionPnl"] for a in session["arms"]] == [50., -500.]
    assert [a["fees"] for a in session["arms"]] == [5., 5.]
