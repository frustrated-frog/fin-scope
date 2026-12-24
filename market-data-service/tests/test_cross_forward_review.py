import json
import sqlite3
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_forward_review as forward
from finscope_market_data.paper import cross_mix_report as mix
from finscope_market_data.paper import cross_regime_report as regimes
from finscope_market_data.paper import daily_python

BASE = "2026-10-30"
DAYS = [BASE]
for _ in range(21):
    DAYS.append(str(next_session(date.fromisoformat(DAYS[-1]))))


def at(i, hour="15:00"):
    return DAYS[i] + "T" + hour + ":00+08:00"


class Index:
    def __init__(self, missing=None):
        self.missing = missing

    def daily_history_as_of(self, symbol, through, count):
        return [
            SimpleNamespace(trade_date=d, close=3800.0, volume=100, is_complete=True)
            for d in DAYS
            if d <= through and d != self.missing
        ]


@pytest.fixture
def db():
    with sqlite3.connect(":memory:") as conn:
        conn.executescript("""
            CREATE TABLE paper_version(id INTEGER PRIMARY KEY, fingerprint TEXT, created TEXT, spec TEXT);
            CREATE TABLE paper_account(id INTEGER PRIMARY KEY, started TEXT, book TEXT);
            CREATE TABLE paper_point(id INTEGER, at TEXT, point TEXT, PRIMARY KEY(id,at));
            CREATE TABLE paper_job(id INTEGER, state TEXT, request TEXT, created TEXT);
        """)
        yield conn
    conn.close()


def books(db, main=10, peer=5, *, same=False, idle=False):
    versions = []
    for key, daily in [(1, main), (2, peer)]:
        fingerprint = "cross-section:9:QUALITY:10000" + (":control" if key == 2 else "")
        db.execute("INSERT INTO paper_version VALUES(?,?,?,?)", (key, fingerprint, at(0), '{"capital":10000}'))
        db.execute("INSERT INTO paper_account VALUES(?,?,?)", (key, at(0, "18:00"), "{}"))
        versions.append({"id": key, "control": key == 2, "capital": 10000})
        code = "600001" if same or key == 1 else "600002"
        qty = 0
        for i in range(1, 22):
            if i in (1, 11) and not idle:
                qty += 100
                order = {
                    "action": "成交",
                    "side": "BUY",
                    "quantity": 100,
                    "price": 10.0,
                    "fee": 5,
                    "code": code,
                }
                opening = {"at": at(i, "09:35"), "events": [order]}
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (key, opening["at"], json.dumps(opening)))
            equity = 10000 if idle else 10000 + daily * i
            cash = 10000 - qty * 10.05
            close = {
                "at": at(i),
                "events": [],
                "equity": equity,
                "cash": cash,
                "holdings": {code: qty} if qty else {},
                "positionValues": {code: equity - cash} if qty else {},
                "receivable": 0,
                "unresolvedActions": [],
                "stale": [],
            }
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (key, close["at"], json.dumps(close)))
    return {"family": "QUALITY", "versions": versions[::-1], "holdout": {"end": BASE}}


def report(db, study, i=20, missing=None, hour="15:00"):
    return forward.review(db, Index(missing), 9, study, datetime.fromisoformat(at(i, hour)))


def test_recent_pnl_uses_prior_marks_and_excludes_prior_trades(db):
    study = books(db)
    writes = db.total_changes
    assert report(db, study, 3)["recent"] is None
    result = report(db, study, 11)
    recent = result["recent"]
    assert (recent["start"], recent["end"]) == (DAYS[8], DAYS[11])
    assert recent["strategy"]["opening"] == 10080
    assert recent["strategy"]["fills"] == 1 and recent["strategy"]["fees"] == 5
    assert recent["control"]["pnl"] == 15
    assert recent["grossGap"] == recent["pnlGap"] == 15 and recent["feeSaving"] == 0
    assert recent["stocks"] == [
        {"code": "600001", "strategy": 30, "control": 0, "gap": 30},
        {"code": "600002", "strategy": 0, "control": 15, "gap": -15},
    ]
    assert recent["reason"] is None and "recent" not in forward.brief(result)
    assert report(db, study, 11, missing=DAYS[9])["recent"]["benchmark"] is None
    assert "没有成交" in report(db, study, 14)["recent"]["reason"]
    assert db.total_changes == writes


def test_recent_report_flags_identical_orders_and_unexplained_pnl(db):
    study = books(db, same=True)
    assert "成交相同" in report(db, study, 11)["recent"]["reason"]
    change(db, 11, equity=10130, cash=8010)
    recent = report(db, study, 11)["recent"]
    assert "未分摊" in recent["attributionIssue"] and "stocks" not in recent


def change(db, i, *, key=1, hour="15:00", **updates):
    (raw,) = db.execute("SELECT point FROM paper_point WHERE id=? AND at=?", (key, at(i, hour))).fetchone()
    db.execute(
        "UPDATE paper_point SET point=? WHERE id=? AND at=?",
        (json.dumps({**json.loads(raw), **updates}), key, at(i, hour)),
    )


def test_mix_rolling_window_preserves_base_position_and_excludes_earlier_fees(db, monkeypatch):
    study = books(db)
    info = {"job": 9, "family": "QUALITY", "capital": 10000, "source": "forward", "phase": "forward"}
    cutoff = datetime.fromisoformat(at(21))
    writes = db.total_changes
    full = mix.simulated(db, Index(), info, study, cutoff)
    assert full.info["version"] == 1 and full.closes[DAYS[0]]["holdings"] == {}
    assert full.closes[DAYS[1]]["equity"] == 10010 and full.closes[DAYS[1]]["fees"] == 5
    monkeypatch.setattr(mix, "MAX_FORWARD", 10)
    series = mix.simulated(db, Index(), info, study, cutoff)
    assert series.info["base"] == DAYS[11] and series.info["end"] == DAYS[-1]
    assert series.closes[DAYS[11]]["holdings"] == {"600001": 200}
    assert series.closes[DAYS[12]]["carried"] == 10 and series.closes[DAYS[12]]["fees"] == 0
    assert len(series.intervals) == 10
    with pytest.raises(ValueError, match="沪深"):
        mix.simulated(db, Index(DAYS[11]), info, study, cutoff)
    assert db.total_changes == writes
    change(db, 21, stale=["600002"], key=2)
    with pytest.raises(ValueError, match="核平"):
        mix.simulated(db, Index(), info, study, cutoff)


def test_mix_rejects_unexplained_cash_changes_even_when_equity_ties(db):
    study = books(db)
    info = {"job": 9, "family": "QUALITY", "capital": 10000, "source": "forward", "phase": "forward"}
    cutoff = datetime.fromisoformat(at(3))
    change(db, 2, equity=10040, receivable=20)
    change(db, 3, equity=10050, cash=9015)
    with pytest.raises(ValueError, match="现金与应收变动"):
        mix.simulated(db, Index(), info, study, cutoff)
    change(db, 2, earnedCash={"600002": 20})
    with pytest.raises(ValueError, match="未核实"):
        mix.simulated(db, Index(), info, study, cutoff)
    change(db, 2, earnedCash={"600001": 20})
    series = mix.simulated(db, Index(), info, study, cutoff)
    assert series.closes[DAYS[2]]["other"] == 20
    assert series.closes[DAYS[3]]["other"] == 0
    change(db, 3, equity=10049.99, cash=9014.99)
    with pytest.raises(ValueError, match="现金与应收变动"):
        mix.simulated(db, Index(), info, study, cutoff)


def test_regime_window_rebases_each_account_on_its_own_previous_close(db, tmp_path):
    study = books(db)
    writes = db.total_changes
    cutoff = datetime.fromisoformat(at(21))
    result = regimes.analyze(tmp_path, regimes.simulation(db, Index(), 9, study, cutoff), cutoff)
    assert result["base"] == DAYS[1] and result["end"] == DAYS[-1]
    assert result["opening"] == [10010, 10005]
    total = result["total"]
    assert total["days"] == 20 and total["changed"] == 1
    assert total["gap"] == pytest.approx(200 / 10010 - 100 / 10005)
    assert total["strategy"] == {"fees": 5, "fills": 1}
    assert result["groups"]["rotation"][-1]["days"] == 20
    with pytest.raises(ValueError, match="沪深"):
        regimes.simulation(db, Index(DAYS[2]), 9, study, cutoff)
    assert db.total_changes == writes
    change(db, 21, stale=["600001"])
    with pytest.raises(ValueError, match="核平"):
        regimes.simulation(db, Index(), 9, study, cutoff)


def test_two_disjoint_periods_continue_actual_equity_and_ignore_later_points(db):
    study = books(db)
    writes = db.total_changes
    assert report(db, study, 0, hour="20:00")["days"] == 0
    before = report(db, study, 20, hour="14:55")
    assert before["verdict"] == "WATCH" and before["days"] == 19
    assert before["blocks"][-1]["days"] == 9
    r = report(db, study)
    assert r["verdict"] == "PRIORITY" and r["days"] == r["window"] == 20
    a, b = r["blocks"]
    assert a["start"] == DAYS[1] and a["end"] == DAYS[10] and b["start"] == DAYS[11]
    assert a["strategy"]["net"] == 0.01 and b["strategy"]["net"] == 100 / 10100
    assert b["control"]["opening"] == 10050 and b["strategy"]["opening"] == 10100
    t = r["total"]
    assert t["positionDays"] == 20 and t["fillDays"] == 2 and t["benchmark"] == 0 and t["gap"] == 0.01
    assert t["strategy"]["fees"] == 10 and t["strategy"]["turnover"] == 0.2
    assert t["strategy"]["pnl"] == 200 and t["control"]["pnl"] == 100
    assert "blocks" not in forward.brief(r)
    assert report(db, study) == r and db.total_changes == writes


def test_rolling_anchor_excludes_first_fills_and_pre_close_orders(db):
    study = books(db)
    r = report(db, study, 21)
    assert r["total"]["strategy"]["opening"] == 10010
    assert r["total"]["strategy"]["fills"] == 1 and r["total"]["strategy"]["fees"] == 5
    assert r["total"]["start"] == DAYS[2] and r["total"]["fillDays"] == 1
    intraday = report(db, study, 11, hour="10:00")
    assert intraday["days"] == 10 and intraday["total"]["strategy"]["fills"] == 1
    assert intraday["total"]["end"] == DAYS[10]


def test_drawdown_does_not_reset_at_split_or_ignore_initial_loss(db):
    study = books(db, main=-20, peer=-10)
    r = report(db, study)
    assert r["verdict"] == "REVIEW"
    assert r["total"]["drawdownGap"] == pytest.approx(0.02)
    assert r["blocks"][1]["strategy"]["drawdown"] == pytest.approx(200 / 9800)
    change(db, 8, key=2, equity=9200, positionValues={"600002": 205})
    assert report(db, study)["verdict"] == "WATCH"


def test_later_confirmation_is_visible_only_when_known_and_never_rewrites_the_point(db):
    study = books(db)
    key = DAYS[1] + "/600001"
    change(db, 1, unresolvedActions=[key])
    confirmed = at(20, "16:00")
    check = {
        "source": forward.cross_rights.BaostockActionProvider.source,
        "instrumentCode": "600001.SH",
        "at": confirmed,
        "fromDate": BASE,
        "throughDate": DAYS[20],
        "exDates": [],
    }
    claim = {
        "code": "600001",
        "day": DAYS[1],
        "verified": True,
        "events": [],
        "confirmedEmptyAt": confirmed,
        "emptyCheck": check,
    }
    db.execute("UPDATE paper_account SET book=? WHERE id=1", (json.dumps({"entitlements": {key: claim}}),))
    writes = db.total_changes
    assert report(db, study)["verdict"] == "INCOMPLETE"
    assert report(db, study, hour="16:00")["verdict"] == "PRIORITY"
    assert report(db, study)["verdict"] == "INCOMPLETE"
    assert db.total_changes == writes


def test_better_returns_with_larger_drawdown_are_not_prioritized(db):
    study = books(db)
    change(db, 9, equity=9500, positionValues={"600001": 505})
    assert report(db, study)["verdict"] == "WATCH"


@pytest.mark.parametrize("kind", ["idle", "same", "expired", "partial", "mixed"])
def test_no_forced_result_and_execution_evidence(db, kind):
    study = books(db, main=5 if kind == "same" else 10, same=kind == "same", idle=kind == "idle")
    if kind == "expired":
        change(db, 7, events=[{"action": "未成交", "reason": "开盘撮合窗口已过"}])
    if kind == "partial":
        fill = {
            "code": "600001",
            "side": "BUY",
            "price": 10.0,
            "quantity": 100,
            "fee": 5,
            "action": "成交",
            "fillStatus": "PARTIAL",
        }
        change(db, 1, hour="09:35", events=[fill])
    if kind == "mixed":
        change(db, 20, equity=10120, positionValues={"600001": 2130})
        change(db, 20, key=2, equity=10130, positionValues={"600002": 2140})
    r = report(db, study)
    assert r["verdict"] == ("PRIORITY" if kind == "partial" else "WATCH")
    assert r["total"]["strategy"]["expired"] == int(kind == "expired")
    assert r["total"]["strategy"]["unfilled"] == int(kind in ("expired", "partial"))


@pytest.mark.parametrize(
    "kind",
    [
        "stale",
        "unresolved",
        "shares",
        "cash",
        "fill",
        "first",
        "gap",
        "mismatch",
        "capital",
        "fingerprint",
        "overlap",
        "missing-previous",
        "missing-index",
        "lag",
    ],
)
def test_missing_or_incompatible_evidence_cannot_rank(db, kind):
    study = books(db)
    if kind == "stale":
        change(db, 4, stale=["600001"])
    if kind == "unresolved":
        change(db, 4, unresolvedActions=["unknown"])
    if kind == "shares":
        change(db, 5, holdings={"600001": 300})
    if kind == "cash":
        change(db, 8, cash=0)
    if kind == "fill":
        change(db, 1, hour="09:35", events=[{"action": "成交"}])
    if kind == "fingerprint":
        db.execute("UPDATE paper_version SET fingerprint='cross-section:10:QUALITY:10000' WHERE id=1")
    if kind == "first":
        db.execute("DELETE FROM paper_point WHERE substr(at,1,10)=?", (DAYS[1],))
    if kind == "gap":
        db.execute("DELETE FROM paper_point WHERE at=?", (at(7),))
    if kind == "mismatch":
        db.execute("DELETE FROM paper_point WHERE id=2 AND at=?", (at(20),))
    if kind == "lag":
        db.execute("DELETE FROM paper_point WHERE at=?", (at(20),))
    if kind == "capital":
        study["versions"][0]["capital"] = 20000
    if kind == "overlap":
        study["holdout"]["end"] = DAYS[1]
    r = report(db, study, missing={"missing-previous": BASE, "missing-index": DAYS[5]}.get(kind))
    assert r["verdict"] == "INCOMPLETE" and r["reason"]
    if kind.startswith("missing"):
        assert r["total"]["benchmark"] is None and r["total"]["gap"] == 0.01


def test_research_priority_breaks_ties_and_does_not_disable_the_repair_path(db, monkeypatch):
    cutoff = datetime.fromisoformat(at(20))

    def parent(job, status, net):
        leg = {"net": net, "fills": 10, "staleMarks": 0}
        phase = {"strategy": leg, "control": {**leg, "net": 0.01}}
        return {
            "managed": True,
            "automatic": False,
            "researchOnly": False,
            "capital": 10000,
            "job": job,
            "version": job,
            "pool": "MARKET_DAILY",
            "program": {"cadence": "DAILY"},
            "performance": {"development": phase, "holdout": phase},
            "forwardReview": {"verdict": status},
            "forwardContributions": {"net": -net * 1000, "end": DAYS[20]},
            "forward": [{"through": at(20), "fills": 1, "unfilled": 0, "netChange": -0.01}],
        }

    entries = {1: parent(1, "PRIORITY", 0.02), 2: parent(2, "WATCH", 0.08), 3: parent(3, "REVIEW", 0.15)}
    monkeypatch.setattr(daily_python, "dynamic_revisions", lambda *args, **kwargs: (entries, {}))
    assert daily_python.leader_candidate(db, cutoff)[0]["job"] == 1
    assert daily_python.revision_candidate(db, cutoff)[0]["job"] == 3
    del entries[1]
    assert daily_python.leader_candidate(db, cutoff)[0]["job"] == 2
    del entries[2]
    assert daily_python.leader_candidate(db, cutoff) is None
