import json
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import decision_inputs, forward_attribution
from finscope_market_data.paper import momentum_experiment as experiment
from finscope_market_data.paper import momentum_trial as trial
from finscope_market_data.paper.engine import EntryAllocation, Rule, advance, new_book
from finscope_market_data.paper.existing_strategy_forward import MOMENTUM_KEY
from finscope_market_data.paper.lab import PaperLab

DAYS = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
START = "2026-11-01T18:00:00+08:00"
CODE = "600001"
RULE = Rule(
    name="动量",
    hypothesis="价格动量",
    entry=0.05,
    exit=-0.02,
    slots=1,
    terms=[{"feature": "momentum", "window": 2, "weight": 1}],
)
HOLD = RULE.model_copy(update={"minimumHoldSessions": 2})
SPEC = {"parent": 1, "codes": [CODE], "capital": 10000, "rule": HOLD.model_dump()}


def at(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}:00+08:00")


def window(end, first, last):
    return [
        SimpleNamespace(
            observed_at=end - timedelta(minutes=5 * (2 - i)),
            open=price,
            close=price,
            high=price + 0.2,
            low=price - 0.2,
            volume=100000,
        )
        for i, price in enumerate([first, first, last])
    ]


def tape(days, start, *, missing_close=None):
    previous = start
    original, held = new_book(10000), new_book(10000)
    rows = []
    for index, day in enumerate(days):
        ticks = (
            [("09:35", 9, 10), ("09:45", 10, 10), ("10:00", 10, 9)]
            if not index
            else [("09:35", 10, 9), ("09:45", 8, 9.5), ("09:55", 9.5, 9.5)]
        )
        if day != missing_close:
            ticks.append(("15:00", 9, 9))
        for clock, first, last in ticks:
            end = at(day, clock)
            ready = end + timedelta(seconds=3)
            histories = {CODE: window(end, first, last)}
            point = advance(held, HOLD, histories, end, ready, 10000)
            forward_attribution.record_marks(held, point)
            control = advance(original, RULE, histories, end, ready, 10000)
            point.update(previousAt=previous, control=control["equity"], controlEvents=control["events"])
            previous = point["at"]
            rows.append((previous, json.dumps(point), decision_inputs.encode(histories, [CODE], ready, ready)))
    return rows


def test_exit_requires_score_and_sellable_loss_and_reentry_lock_resets_next_session():
    rows = tape(DAYS, START)
    curves = trial.replay(SPEC, rows, START, audit=True)
    assert len(curves) == 5
    for points in curves.values():
        assert not any(e["side"] == "SELL" for p in points[:4] for e in p["events"])
    assert not curves["hold"][4]["events"]
    assert curves["early"][4]["events"][0]["reason"] == trial.EARLY
    # The sale is made on the first eligible complete bar, not at the signal's close.
    assert [(e["action"], e["side"]) for e in curves["early"][5]["events"]] == [("成交", "SELL"), ("信号", "BUY")]
    assert [(e["action"], e["side"]) for e in curves["both"][5]["events"]] == [("成交", "SELL")]
    assert not curves["both"][6]["holdings"]
    assert curves["both"][10]["holdings"][CODE] > 0
    assert curves["lock"][9]["events"][0]["side"] == "SELL"
    assert not curves["lock"][10]["holdings"]
    full, recent, earlier = trial.summarize(curves, 10000, DAYS[0])
    assert full["arms"]["early"]["repurchases"] > 0
    assert full["arms"]["both"]["repurchases"] == full["arms"]["lock"]["repurchases"] == 0
    assert full["arms"]["hold"]["earlySells"] == 0
    assert any(t["early"] and t["side"] == "SELL" for t in full["arms"]["early"]["trades"])
    assert recent["after"] == DAYS[1] and earlier["after"] == DAYS[0]
    for arm, stats in recent["arms"].items():
        assert stats["opening"] == curves[arm][7]["equity"]
        assert stats["openingMarks"] == curves[arm][7]["positionValues"]
        assert stats["closingMarks"] == curves[arm][-1]["positionValues"]
        assert stats["fills"] == len(stats["trades"])
        assert all(t["at"] > curves[arm][7]["at"] for t in stats["trades"])
        assert stats["pnl"] == pytest.approx(sum(stats["stocks"].values()))
        assert stats["pnl"] == pytest.approx(stats["beforeFees"] - stats["fees"])


def test_loss_uses_buy_cost_and_does_not_relax_profitable_exits_or_skip_normal_two_day_exit():
    book = {"positions": {CODE: {"lots": [[DAYS[0], 100]], "cost": 1005.0}}}
    for day, price, expected in [(1, 10.05, None), (1, 10.04, trial.EARLY), (1, 11, None), (2, 11, trial.REGULAR)]:
        end = at(DAYS[day], "10:00")
        assert trial.loss_exit(CODE, 0, {}, book, {CODE: window(end, 12, price)}, end) == expected


def test_blocked_top_name_does_not_promote_the_next_rank_or_change_an_ordinary_book():
    end = at(DAYS[0], "10:00")
    histories = {CODE: window(end, 8, 10), "600002": window(end, 9, 10)}
    blocked = advance(
        new_book(10000),
        RULE,
        histories,
        end,
        end,
        10000,
        entry_allocation=EntryAllocation(1, 1, 1, blocked_buys=frozenset({CODE})),
    )
    ordinary = advance(new_book(10000), RULE, histories, end, end, 10000)
    assert not blocked["events"] and ordinary["events"][0]["code"] == CODE
    assert blocked["scores"] == ordinary["scores"]


def test_missing_intraday_closes_are_disclosed_and_not_used_as_endpoints():
    rows = tape(DAYS, START, missing_close=DAYS[1])
    curves = trial.replay(SPEC, rows, START, audit=True)
    full, interval = trial.summarize(curves, 10000, DAYS[0])
    assert full["observed"] == len(rows) == 19 and full["expected"] == 240
    assert full["missingCloses"] == [DAYS[1]] and interval["after"] == DAYS[0]


@pytest.mark.parametrize(
    "issue", ["missing", "clock", "future", "universe", "control", "equity", "score", "engine", "broken"]
)
def test_does_not_publish_approximate_or_leaking_replay(issue):
    rows = tape(DAYS, START)
    stamp, raw, payload = rows[0]
    p = json.loads(raw)
    histories, ready, universe = decision_inputs.decode(payload)
    if issue == "clock":
        ready -= timedelta(seconds=5)
    elif issue == "future":
        histories[CODE][-1].observed_at += timedelta(minutes=5)
    elif issue == "universe":
        universe.append("000001")
    elif issue == "control":
        p["controlEvents"] = []
    elif issue == "equity":
        p["equity"] += 0.01
    elif issue == "score":
        p["scores"][CODE] = 0
    elif issue == "engine":
        p["rankedEngine"] = "UNKNOWN"
    elif issue == "broken":
        p["previousAt"] = "missing"
    rows[0] = (
        stamp,
        json.dumps(p),
        None if issue == "missing" else decision_inputs.encode(histories, universe, ready, ready),
    )
    with pytest.raises(ValueError):
        trial.replay(SPEC, rows, START, audit=True)


def insert(db, rows):
    for stamp, raw, payload in rows:
        db.execute("INSERT INTO paper_point VALUES(37,?,?)", (stamp, raw))
        db.execute("INSERT INTO paper_decision_input VALUES(37,?,?)", (stamp, payload))


@pytest.fixture
def database(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at(DAYS[-1], "17:00").astimezone(tz)

    monkeypatch.setattr(experiment, "datetime", Clock)
    db_path = tmp_path / "paper-trading.db"
    lab = PaperLab(db_path, lambda: None)
    with lab.db() as db:
        for key, identity, spec in [
            (1, "original", {**SPEC, "rule": RULE.model_dump(), "parent": None}),
            (37, MOMENTUM_KEY, SPEC),
        ]:
            db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}',?)", (key, identity, json.dumps(spec), START))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(37,?,'{}','RUNNING')", (START,))
        insert(db, tape(DAYS, START))
    return db_path


def test_registration_is_write_once_and_never_creates_an_account_or_changes_source(database):
    before = database.read_bytes()
    now = at(DAYS[-1], "18:00")
    assert "尚未登记" in experiment.report(database, 37, None, now)["reason"]
    assert not experiment.path(database).exists()
    archive = experiment.register(database)
    assert archive == experiment.register(database)
    assert database.read_bytes() == before
    assert "尚未登记" in experiment.report(database, 37, DAYS[-2], now)["reason"]
    assert experiment.report(database, 37, None, now)["observation"]["elapsed"] == 0
    with pytest.raises(ValueError, match="账户编号"):
        experiment.report(database, 1, None, now)
    with sqlite3.connect(database) as db:
        db.execute("UPDATE paper_version SET spec=json_set(spec,'$.capital',12000) WHERE id=37")
    with pytest.raises(ValueError, match="本金"):
        experiment.register(database)


def test_future_starts_from_new_cash_caps_at_twenty_sessions_and_does_not_project_into_the_past(database):
    saved = experiment.register(database)
    schedule = saved["result"]["schedule"]
    assert len(schedule) == 20 and schedule[0] == "2026-11-09"
    future = tape(schedule + ["2026-12-07"], saved["result"]["lastAt"])
    with sqlite3.connect(database) as db:
        insert(db, future)
    now = at("2026-12-07", "16:00")
    first = experiment.report(database, 37, schedule[0], now)["observation"]
    assert first["elapsed"] == 1 and first["periods"][0]["end"] == schedule[0]
    assert all(x["opening"] == 10000 for x in first["periods"][0]["arms"].values())
    result = experiment.report(database, 37, None, now)["observation"]
    assert result["elapsed"] == 20 and result["periods"][0]["end"] == schedule[-1]
    with sqlite3.connect(database) as db:
        db.execute("DELETE FROM paper_decision_input WHERE at=?", (future[0][0],))
    failed = experiment.report(database, 37, None, now)
    assert not failed["observation"]["periods"] and failed["history"] == saved["result"]["history"]


def test_registration_requires_a_real_close_and_rejects_tampering(database):
    saved = experiment.register(database)
    assert "缺少" in experiment.report(database, 37, None, at("2026-11-09", "16:00"))["observation"]["reason"]
    saved["result"]["base"] = DAYS[0]
    experiment.path(database).write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="摘要"):
        experiment.register(database)
    experiment.path(database).unlink()
    with sqlite3.connect(database) as db:
        db.execute("DELETE FROM paper_point WHERE at LIKE '2026-11-06T15:00%'")
    with pytest.raises(ValueError, match="完成收盘"):
        experiment.register(database)
    assert not experiment.path(database).exists()
