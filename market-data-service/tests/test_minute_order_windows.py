"""Only ordinary forward orders need a complete matching bar after the final publication."""
import json
from datetime import timedelta

import pytest
from test_minute_freshness import A, END, bar

from finscope_market_data.paper import lab as paper
from finscope_market_data.paper import minute_poll
from finscope_market_data.paper.classic_recipe import Recipe
from finscope_market_data.paper.engine import advance, new_book, synchronize_signals
from finscope_market_data.paper.research import PythonRule


def at(clock):
    hour, minute = map(int, clock.split(":"))
    return END.replace(hour=hour, minute=minute)


def prepare(tmp_path, *, recipe=None, paired=False, personal=False):
    lab = paper.PaperLab(tmp_path / "paper.db", lambda: None)
    if personal:
        lab.source_path = tmp_path / "source.db"
    rule = PythonRule(kind="python", name="test", hypothesis="test", factor="test", code="pass",
                      image="sha256:" + "a" * 64, snapshot="b" * 64, recipe=recipe, executionVersion=2)
    spec = paper.Research(rule=rule, pool="COHORT", source="test", capital=10000, codes=[A.code], origin="test")
    book = new_book(spec.capital)
    if recipe:
        book["rebalancePlan"] = dict(at=at("10:15").isoformat(), updated=at("11:15").isoformat(),
                                     expires=at("14:45").isoformat(), status="进行中", fills=0, fees=0,
                                     legs={A.code: dict(target=100, score=1, weight=.1)})
        if paired:
            book["ruleShadow"] = json.loads(json.dumps(book))
    elif paired:
        book.update(control=new_book(spec.capital), controlRule=rule.model_dump())
    start = at("09:30").isoformat()
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'test',?,'{}',?)", (spec.model_dump_json(), start))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(1,?,?,'运行')", (start, json.dumps(book)))
    return lab


async def update(lab, monkeypatch, slot, delay=13):
    end = at(slot)
    now = end + timedelta(seconds=delay)
    monkeypatch.setattr(paper, "stamp", lambda: now)
    with lab.db() as db:
        row = db.execute("SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id)").fetchone()
    timeline = {"COHORT": [dict(at=at("09:30").isoformat(), codes=[A.code])]}
    result = await lab.update_account(row, {A.code: [bar(end=end)]}, now, timelines=timeline)
    assert result == (minute_poll.AccountOutcome.COMMITTED, end)
    with lab.db() as db:
        point, book = db.execute("SELECT point,book FROM paper_point JOIN paper_account USING(id) WHERE at=?",
                                 (end.isoformat(),)).fetchone()
    return json.loads(point), json.loads(book)


@pytest.mark.parametrize(("family", "paired"), [("TREND", False), ("AI_DEFENSIVE", True)])
async def test_unmatchable_remainder_waits_through_lunch_and_rechecks_frozen_target(tmp_path, monkeypatch, family, paired):
    lab = prepare(tmp_path, recipe=Recipe(family=family, period="1d"), paired=paired)
    for slot in ("11:25", "11:30"):
        point, book = await update(lab, monkeypatch, slot)
        assert not book["pending"] and not point["events"] and point["orderWindowBlocks"] == [A.code]
        leg = book["rebalancePlan"]["legs"][A.code]
        assert leg["remaining"] == leg["target"] == 100 and "窗口" in leg["reason"]
        assert book["cash"] == 10000 and book["fills"] == 0
        if paired:
            assert not book["ruleShadow"]["pending"] and not point.get("ruleEvents")
    point, book = await update(lab, monkeypatch, "13:05")
    order, = book["pending"]
    assert order["planAt"] == at("10:15").isoformat()
    assert order["available"] == (at("13:05") + timedelta(seconds=13)).isoformat()
    assert [e["action"] for e in point["events"]] == ["信号"]
    if paired:
        assert point["events"] == point["ruleEvents"]
    await update(lab, monkeypatch, "13:10")
    point, book = await update(lab, monkeypatch, "13:15")
    assert not book["pending"] and book["fills"] == 1
    assert [(e["action"], e["quantity"]) for e in point["events"]] == [("成交", 100)]
    assert book["rebalancePlan"]["status"] == "已完成"
    if paired:
        assert book["ruleShadow"]["fills"] == 1


@pytest.mark.parametrize(("clock", "seconds", "paired", "personal", "issued"), [
    ("11:20", 300, False, False, True), ("11:25", 4, False, False, False),
    ("11:30", 4, True, False, False), ("14:50", 300, True, False, True),
    ("14:55", 4, False, False, False), ("15:00", 4, True, False, False),
    ("11:25", 4, False, True, True),
])
async def test_target_orders_check_final_clock_without_changing_personal_accounts(
        tmp_path, monkeypatch, clock, seconds, paired, personal, issued):
    lab = prepare(tmp_path, paired=paired, personal=personal)

    async def forward(book, rule, spec, history, end, seen, decision_clock):
        return advance(book, None, history, end, seen, spec.capital, universe=spec.codes,
                       decide=lambda *_: ({A.code: .5}, {A.code: 1.}), decision_clock=decision_clock)

    monkeypatch.setattr(lab, "forward", forward)
    point, book = await update(lab, monkeypatch, clock, delay=seconds)
    assert bool(point["events"]) == bool(book["pending"]) == issued
    assert point.get("orderWindowBlocks", []) == ([] if issued else [A.code])
    if paired:
        assert bool(point["controlEvents"]) == bool(book["control"]["pending"]) == issued


def test_only_fresh_order_is_blocked_after_paired_decision_crosses_last_valid_instant():
    plan = at("10:15").isoformat()
    sell = dict(code=A.code, side="SELL", available=at("11:25").isoformat(), planAt=plan)
    prior = dict(sell, available=at("11:20").isoformat())
    fixed = dict(sell, entryAt=at("11:30").isoformat())
    filled = dict(prior, action="成交", quantity=100)
    point = dict(events=[filled, dict(sell, action="信号"), dict(fixed, action="信号")], reason="调仓")
    comparison = point["events"]
    book = dict(pending=[prior, sell, fixed])
    for _ in range(2):
        synchronize_signals(book, point, at("11:25") + timedelta(microseconds=1), require_window=True)
        assert book["pending"] == [prior, fixed]
        assert comparison == point["events"] == [filled, dict(fixed, action="信号")]
        assert point["orderWindowBlocks"] == [A.code]


def test_target_replay_still_uses_its_original_decision_protocol():
    close = at("11:25")
    book = new_book(10000)
    point = advance(book, None, {A.code: [bar(end=close)]}, close, close + timedelta(seconds=12), 10000,
                    decide=lambda *_: ({A.code: .5}, {A.code: 1.}))
    assert len(book["pending"]) == 1
    assert [e["action"] for e in point["events"]] == ["信号"]
