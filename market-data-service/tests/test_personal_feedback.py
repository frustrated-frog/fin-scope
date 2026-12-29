import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.paper import cross_live, personal_feedback as feedback, personal_jobs, personal_portfolio
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.personal_profile import Profile, current

NOW = datetime.fromisoformat("2026-12-15T20:00:00+08:00")
DATES = [NOW.date()]
for _ in range(24):
    DATES.insert(0, previous_session(DATES[0]))
DAYS = [str(d) for d in DATES]


def fixture(tmp_path, n, *, difference=True, step=-10):
    lab = personal_jobs.isolated(PaperLab(tmp_path / "general.db", None))
    bars = [SimpleNamespace(trade_date=day, close=3000, is_complete=True, volume=10) for day in DAYS]
    lab.index_store = SimpleNamespace(daily_history_as_of=lambda *_: bars)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("""INSERT INTO paper_job(id,state,created,request) VALUES(1,'DONE',?,
            '{"revision":1,"programs":[{"name":"样本"}]}')""", (DAYS[-n-1],))
        for i in [1, 2]:
            code = "600001" if i == 1 or not difference else "600002"
            book = dict(new_book(10000), personalProfile=Profile().model_dump(), profileRevision=1)
            db.execute("INSERT INTO paper_version VALUES(?,?,?,?,?)", (i, str(i), '{}', '{}', DAYS[-n-1]))
            db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,?,?,?)",
                       (i, DAYS[-n-1] + "T20:00:00+08:00", json.dumps(book), "模拟"))
            db.execute("INSERT INTO paper_simulation_tier VALUES(?,?,?,?,?)", (i, 1, "VALUE", "CORE", i == 2))
            for k, day in enumerate(DAYS[-n:], start=1):
                equity = 10000 + (k * step if i == 1 else 0)
                close = dict(at=day+"T15:00:00+08:00", equity=equity, cash=8995., holdings={code: 100},
                             stale=[], unresolvedActions=[], events=[], receivable=0, positionValues={code: equity - 8995})
                if k == 1:
                    op = dict(at=day+"T09:35:00+08:00", targetDeviation={"targetCount": 2, "targetHeld": 1},
                              zeroLots=["000001"], events=[dict(code=code, side="BUY", action="成交", quantity=100,
                                                                fee=5, stampTax=0, price=10)])
                    db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, op["at"], json.dumps(op)))
                db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, close["at"], json.dumps(close)))
    return lab


def view(lab, now=NOW):
    with lab.db() as db:
        return feedback.reviews(db, 1, lab.index_store, now)[0]


def test_settled_only_pair_and_cost_bridge_ignore_later_open_and_other_profiles(tmp_path):
    lab = fixture(tmp_path, 1)
    with lab.db() as db:
        db.execute("""INSERT INTO paper_point VALUES(1,'2026-12-16T09:35:00+08:00','{"unsettled":true}')""")
        assert feedback.reviews(db, 2, lab.index_store, NOW) == []
    data = view(lab)
    assert data["verdict"] == "WATCH" and data["days"] == 1
    main = data["main"]
    assert main["net"] == -.001 and main["fees"] == 5 and main["turnover"] == .1
    assert main["minimumFees"] == main["missed"] == main["zeroLots"] == 1
    assert main["losers"] == [{"code": "600001", "net": -10, "fees": 5}]
    assert not view(lab, NOW.replace(hour=13))["days"]
    assert not lab.source_path.exists()


@pytest.mark.parametrize("days,different,step,state", [
    (19, True, -10, "WATCH"), (20, False, -10, "WATCH"), (20, True, 10, "LEADING"),
    (20, True, -10, "EXCLUDED"), (22, True, 0, "WATCH"),
])
def test_two_contiguous_nonoverlapping_windows_need_actual_differences(tmp_path, days, different, step, state):
    lab = fixture(tmp_path, days, difference=different, step=step)
    data = view(lab)
    assert data["verdict"] == state
    assert data["days"] == min(20, days)
    assert data["blocks"][0]["end"] < data["blocks"][1]["start"]
    if days > 20:
        assert data["main"]["fills"] == 0
        assert data["start"] == DAYS[-20]
    if days == 20:
        assert data["blocks"][1]["net"] == pytest.approx((10000+20*step)/(10000+10*step)-1)


@pytest.mark.parametrize("change", [
    "DELETE FROM paper_point WHERE id=2 AND at LIKE '2026-12-15%'",
    "DELETE FROM paper_point WHERE at LIKE '2026-12-04%'",
    """UPDATE paper_point SET point=json_set(point,'$.stale',json('["600001"]')) WHERE at LIKE '%T15:%'""",
    """UPDATE paper_point SET point=json_set(point,'$.unresolvedActions',json('["x"]')) WHERE id=1""",
    "UPDATE paper_point SET point=json_set(point,'$.cash',0) WHERE id=2",
])
def test_missing_settlement_rights_or_broken_marks_block_assessment(tmp_path, change):
    lab = fixture(tmp_path, 20)
    with lab.db() as db:
        db.execute(change)
    assert view(lab)["verdict"] == "INCOMPLETE"
    feedback.record(lab, NOW)
    with lab.db() as db:
        assert not db.execute("SELECT 1 FROM personal_review").fetchone()


def test_record_once_blocks_only_new_members_and_does_not_stop_any_simulation(tmp_path):
    lab = fixture(tmp_path, 20)
    with lab.db() as db:
        before = list(map(tuple, db.execute("SELECT * FROM paper_account ORDER BY id")))
    for _ in range(2):
        personal_jobs.schedule(lab, NOW)
    with pytest.raises(ValueError, match="淘汰"):
        personal_portfolio.configure(lab, 1, [1], NOW)
    with lab.db() as db:
        assert db.execute("SELECT count(*) FROM personal_review").fetchone()[0] == 1
        assert feedback.latest(db, 1, DAYS[-1]) == {1: (DAYS[-1], "EXCLUDED")}
        assert list(map(tuple, db.execute("SELECT * FROM paper_account ORDER BY id"))) == before
        assert db.execute("SELECT count(*) FROM paper_job").fetchone()[0] == 1
        db.execute("INSERT INTO personal_review VALUES(1,'2026-12-16',1,'LEADING','{}','x')")
        assert feedback.latest(db, 1, "2026-12-16")[1][1] == "LEADING"
    assert view(lab)["excluded"]


def test_no_benchmark_or_partial_window_does_not_remove_existing_members(tmp_path):
    lab = fixture(tmp_path, 20)
    bars = lab.index_store.daily_history_as_of()
    old = bars.pop()
    assert view(lab)["verdict"] == "INCOMPLETE"
    master = personal_portfolio.configure(lab, 1, [1], NOW)
    bars.append(old)
    feedback.record(lab, NOW)
    assert personal_portfolio.configure(lab, 1, [1], NOW) == master


def test_opening_marks_distinguish_rounding_from_missing_quote_without_creating_orders():
    book = dict(new_book(10000), personalProfile=Profile().model_dump(), profileRevision=1)
    day = datetime.fromisoformat("2026-12-15T09:35:00+08:00")
    cross_live.freeze_weights(book, {"600001": .15, "600002": .15}, DAYS[-2], day.date(), NOW)
    quote = SimpleNamespace(open=25., high=26., low=24., volume=10000)
    point = cross_live.match_weight_open(book, {"600001": quote}, day, day, 10000)
    assert point["zeroLots"] == ["600001"]
    assert [e["code"] for e in point["events"]] == ["600002"]
    assert book["cash"] == 10000


def test_first_combined_close_recovers_only_matching_book_marks_without_overwriting_original(tmp_path):
    lab = fixture(tmp_path, 1)
    master = personal_portfolio.configure(lab, 1, [1], NOW)
    stamp = DAYS[-1] + "T15:00:00+08:00"
    p = dict(at=stamp, cash=9000., equity=10000., holdings={"600001": 100}, events=[], stale=[])
    with lab.db() as db:
        db.execute("INSERT INTO paper_point VALUES(?,?,?)", (master, stamp, json.dumps(p)))
        book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (master,)).fetchone()[0])
        book.update(last=stamp, positions={"600001": dict(price=10., pricedAt=stamp, lots=[[DAYS[-1], 100]])})
        db.execute("UPDATE paper_account SET book=? WHERE id=?", (json.dumps(book), master))
    feedback.record(lab, NOW)
    with lab.db() as db:
        db.execute("UPDATE paper_account SET book=json_set(book,'$.last',null) WHERE id=?", (master,))
        assert json.loads(db.execute("SELECT point FROM paper_point WHERE id=?", (master,)).fetchone()[0]) == p
    assert view(lab)["verdict"] == "PORTFOLIO"


def test_direction_uses_only_settled_aggregates_and_rotates_evidence(tmp_path):
    row = view(fixture(tmp_path, 1))
    first = feedback.brief([row])
    assert first["topic"] == "LOTS" and first["through"] == DAYS[-1]
    assert first["samples"][0]["worstNet"] == -10
    assert "600001" not in str(first) and "holdings" not in str(first)
    assert feedback.brief([row], ["LOTS"])["topic"] == "COST"
    assert feedback.brief([row], ["LOTS", "COST"])["topic"] == "LOSS"
    row["main"]["switchDays"] = 1
    assert feedback.brief([row], ["LOTS", "COST", "LOSS"])["topic"] == "TURNOVER"
    assert feedback.brief([{"reason": "缺少行情"}])["topic"] == "DISCOVER"


def test_desk_shows_today_but_repeated_request_keeps_frozen_feedback(tmp_path, monkeypatch):
    from finscope_market_data.paper import personal_desk
    lab = fixture(tmp_path, 1)
    monkeypatch.setattr(personal_jobs, "dates", lambda *_: ("2026-09-29", "2026-12-14"))
    job = personal_jobs.enqueue(lab, 1, "LOTS", NOW)["jobId"]
    with lab.db() as db:
        db.execute("UPDATE paper_job SET request=json_set(request,'$.profile',json(?)) WHERE id=1",
                   (Profile().model_dump_json(),))
        db.execute("DELETE FROM paper_point WHERE id=1")
    assert personal_jobs.enqueue(lab, 1, "LOTS", NOW)["jobId"] == job
    snap = personal_desk.snapshot(lab, job, NOW)
    assert snap["validation"]["reports"][0]["verdict"] == "WATCH"
    assert snap["jobs"][0]["feedback"]["samples"][0]["net"] == -.001


@pytest.mark.parametrize("events", [None, [{"ex_date": DAYS[-1]}], []])
async def test_private_same_close_retry_only_confirms_empty_actions_without_rewriting_marks(tmp_path, events):
    lab = fixture(tmp_path, 1)
    key = DAYS[-1] + "/600001"
    claim = {"code": "600001", "day": DAYS[-1], "shares": 100, "verified": False}
    with lab.db() as db:
        db.execute("UPDATE paper_account SET book=json_set(book,'$.crossMarkDay',?,'$.entitlements',json(?)) WHERE id=1",
                   (DAYS[-1], json.dumps({key: claim})))
        db.execute("UPDATE paper_point SET point=json_set(point,'$.unresolvedActions',json(?)) WHERE id=1 AND at LIKE '%T15:%'",
                   (json.dumps([key]),))
        row = db.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        raw = db.execute("SELECT point FROM paper_point WHERE id=1 AND at LIKE '%T15:%'").fetchone()[0]

    async def actions(code, start, end):
        assert code == "600001" and start == end == DAYS[-1]
        return events

    lab.action_events = actions
    assert view(lab)["verdict"] == "INCOMPLETE"
    changed = await cross_live.closing_rights(lab, [row], NOW)
    if events != []:
        assert not changed and view(lab)["verdict"] == "INCOMPLETE"
        return
    assert cross_live.write(lab, row, changed[1], "权益复核")
    metrics = view(lab)["main"]
    assert metrics["confirmedEmpty"] == {key: NOW.isoformat()} and metrics["pnl"] == -10
    with lab.db() as db:
        assert db.execute("SELECT point FROM paper_point WHERE id=1 AND at LIKE '%T15:%'").fetchone()[0] == raw
        assert not await cross_live.closing_rights(lab, [db.execute("SELECT * FROM paper_account WHERE id=1").fetchone()], NOW)


def trial_fixture(tmp_path, n=3):
    lab = fixture(tmp_path, n)
    with lab.db() as db:
        db.execute("DELETE FROM paper_point")
        for i in (1, 2):
            db.execute("UPDATE paper_account SET book=json_set(book,'$.costTrial',json(?)) WHERE id=?",
                       (json.dumps({"job": 1, "parent": 8, "firstDay": DAYS[-n], "control": i == 2}), i))
            cash = 10000
            shares = 0
            for index, day in enumerate(DAYS[-n:]):
                events, decisions = [], []
                buy = index == 0 or i == 2 and index == 1
                if buy:
                    events = [{"code": "600001", "side": "BUY", "action": "成交", "fee": 5., "stampTax": 0.,
                               "executionOpen": 8., "price": 8., "quantity": 100}]
                    cash -= 805
                    shares += 100
                if i == 1 and index in (1, 2):
                    decisions = [{"code": "600001", "day": day, "side": "ADD", "retained": True, "planned": 100, "before": 100,
                                  "reason": "略过小额加仓", "opening": 8., "amount": 800.}]
                opening = {"at": day + "T09:35:00+08:00", "events": events, "holdings": {"600001": shares},
                           "lotDecisions": decisions, "targetDeviation": {"targetCount": 1, "targetHeld": 1, "deviation": .04}}
                value = shares * (8 + index)
                closing = {"at": day + "T15:00:00+08:00", "events": [], "holdings": {"600001": shares},
                           "positionValues": {"600001": value}, "cash": cash, "equity": cash + value, "receivable": 0}
                for p in (opening, closing):
                    db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, p["at"], json.dumps(p)))
    return lab


def test_forward_cost_separates_repeated_skip_actual_fills_and_stock_loss(tmp_path):
    lab = trial_fixture(tmp_path)
    row = view(lab)
    assert row["verdict"] == "COST" and not row["excluded"] and row["costParent"] == 8
    assert feedback.brief([row])["samples"] == []
    assert row["main"]["deviation"] == .04
    assert row["main"]["exposure"] < row["control"]["exposure"]
    e = row["experiment"]
    assert e["fills"] == -1 and e["retained"] == e["different"] == 2 and e["repeated"] == 1
    assert [d["controlFilled"] for d in e["decisions"]] == [100, 0]
    assert len(e["series"]) == 3 and e["series"][-1][0] == DAYS[-1]
    assert e["stocks"] == [{"code": "600001", "amount": -200}]
    assert e["saved"] == 5 and e["other"] == -200 and e["net"] == e["endingGap"] == -195
    assert e["residual"] == e["receivable"] == 0
    feedback.record(lab, NOW)
    with lab.db() as db:
        assert feedback.latest(db, 1, DAYS[-1]) == {}


def test_rolling_forward_cost_does_not_attribute_opening_gap_twice(tmp_path):
    row = view(trial_fixture(tmp_path, 22))
    effect = row["experiment"]
    assert row["days"] == 20 and effect["openingGap"] == -95 and effect["endingGap"] == -2095
    assert effect["net"] == -2000 and effect["saved"] == effect["residual"] == 0
    assert effect["stocks"][0]["amount"] == -2000
    # The first skip was on the baseline day. Only the second belongs in this window.
    assert effect["repeated"] == effect["retained"] == effect["reviewed"] == 1
    assert effect["decisions"][0]["day"] == row["start"] and effect["decisions"][0]["repeated"]
    assert effect["fills"] == 0


@pytest.mark.parametrize("update", [
    "UPDATE paper_point SET point=json_set(point,'$.trialGap',1) WHERE id=2 AND at LIKE '%T15:%'",
    """UPDATE paper_point SET point=json_set(point,'$.unpricedTargets',json('["600001"]'))
        WHERE id=1 AND at LIKE '%T09:%'""",
    "DELETE FROM paper_point WHERE at LIKE '2026-12-11%'",
    "UPDATE paper_point SET point=json_set(point,'$.events[0].executionOpen',null) WHERE id=2 AND json_array_length(point,'$.events')>0",
])
def test_incomplete_forward_evidence_never_becomes_zero_pnl(tmp_path, update):
    lab = trial_fixture(tmp_path)
    with lab.db() as db:
        assert db.execute(update).rowcount
    row = view(lab)
    assert row["verdict"] == "INCOMPLETE" and row["reason"] and "experiment" not in row


def test_pending_incomplete_book_does_not_rewrite_an_existing_review(tmp_path, monkeypatch):
    lab = fixture(tmp_path, 1)
    feedback.record(lab, NOW)
    with lab.db() as writer:
        writer.execute("INSERT INTO paper_version VALUES(3,'3','{}','{}',?)", (DAYS[-2],))
        writer.execute("""INSERT INTO paper_account(id,started,book,status)
            SELECT 3,started,json_set(book,'$.members',json('[1]')),status FROM paper_account WHERE id=1""")
        writer.execute("""INSERT INTO paper_point SELECT 3,at,json_set(point,'$.stale',json('["600001"]'))
            FROM paper_point WHERE id=1 AND at LIKE '%T15:%'""")
        writer.commit()
        before = list(map(tuple, writer.execute("SELECT * FROM personal_review")))
        writer.execute("BEGIN IMMEDIATE")
        visited = []
        analyze = feedback.analyze

        def observe(db, store, row, through, cache):
            visited.append(row["id"])
            return analyze(db, store, row, through, cache)

        monkeypatch.setattr(feedback, "analyze", observe)
        feedback.record(lab, NOW)
        assert visited == [3]
        assert list(map(tuple, writer.execute("SELECT * FROM personal_review"))) == before


@pytest.mark.parametrize("updates,invalidated", [(1, False), (1, True), (2, False)])
def test_recheck_snapshot_after_concurrent_settlement(tmp_path, monkeypatch, updates, invalidated):
    lab = fixture(tmp_path, 1)
    with lab.db() as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        current(writer)
        analyze = feedback.analyze
        calls = []

        def settle(db, store, row, through, cache):
            calls.append(row["id"])
            if len(calls) <= updates:
                writer.execute("UPDATE paper_account SET revision=revision+1 WHERE id=1")
                if invalidated:
                    writer.execute("DELETE FROM paper_point WHERE id=2")
                writer.commit()
            return analyze(db, store, row, through, cache)

        monkeypatch.setattr(feedback, "analyze", settle)
        feedback.record(lab, NOW)
        assert calls == [1, 1]
        saved = writer.execute("SELECT count(*) FROM personal_review").fetchone()[0]
        assert saved == int(not invalidated and updates == 1)
        if updates == 2:
            feedback.record(lab, NOW)
            assert writer.execute("SELECT count(*) FROM personal_review").fetchone()[0] == 1
