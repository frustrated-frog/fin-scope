from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from copy import deepcopy
import pytest
from finscope_market_data.paper import opportunity_accounts as ctl
from finscope_market_data.paper.opportunity_runtime import simulate_bar
from finscope_market_data.paper.opportunity_terminal import display_state
from finscope_market_data.paper.opportunity_decisions import Decision, reviewed
from finscope_market_data.paper.research_rights import refresh, unresolved
from finscope_market_data.paper.releases.manifest import verify_v2
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.alpha_daily import ZONE


def test_pause_resume_does_not_revive_existing_orders(tmp_path):
    now = datetime(2026, 12, 2, 20, tzinfo=ZONE)
    ctl.change(tmp_path, "A06/rev2", "PAUSED", now)
    block = {"orders": [dict(code="000001")]}
    with ctl.transaction(tmp_path) as db:
        frozen, refused = ctl.filter_block(db, "A06/rev2", now.isoformat(), block)
    assert len(refused) == 1 and not frozen["orders"] and block["orders"]
    ctl.change(tmp_path, "A06/rev2", "RUNNING", now + timedelta(minutes=5))
    with ctl.transaction(tmp_path) as db:
        assert ctl.blocked(db, "A06/rev2", now.isoformat())
        assert ctl.blocked(db, "A07/event", now.isoformat()) is None
    ctl.change(tmp_path, "A06/rev2", "STOPPED", now)
    with pytest.raises(ValueError):
        ctl.change(tmp_path, "A06/rev2", "RUNNING", now)
    assert display_state(None, [], None) == "OPENED"
    assert display_state(None, [{"halted": True}], None) == "RISK_STOP"


def test_independent_successor_and_delayed_matching(tmp_path):
    t = datetime(2026, 12, 2, 20, tzinfo=ZONE)
    ctl.start_release(tmp_path, "A06", t)
    ctl.start_release(tmp_path, "A06", t)
    state = ctl.successor(tmp_path, "A06")
    assert state["digest"] == verify_v2()
    assert (
        state["book"]["cash"] == 10000
        and not state["events"]
        and not ctl.successor(tmp_path, "A07")
    )
    c = "000001"
    frame = {
        "asOf": "2026-12-02",
        "created": t.isoformat(),
        "rows": [dict(code=c, score=1, name="样本", sector="设备", price=10, lot=100)],
    }

    def sample(minute):
        return NS(
            observed_at=datetime(2026, 12, 3, 9, minute, tzinfo=ZONE),
            low=9.94,
            open=10,
            high=10.3,
            close=10,
            volume=100000,
        )

    series = {c: [sample(35)]}
    simulate_bar(
        "A06", state, frame, series, sample(35).observed_at + timedelta(seconds=5), None
    )
    assert len(state["pending"]) == 1 and state["book"]["fills"] == 0
    series[c].append(sample(40))
    simulate_bar("A06", state, frame, series, sample(40).observed_at, None)
    assert state["book"]["fills"] == 0
    series[c].append(sample(45))
    simulate_bar("A06", state, frame, series, sample(45).observed_at, None)
    assert state["book"]["fills"] == 1 and state["events"][0]["at"].endswith("09:45:00")
    assert state["book"]["positions"][c]["lots"] == [["2026-12-03", 300]]


@pytest.mark.asyncio
async def test_unresolved_entitlement_after_sale_and_payment():
    book = new_book(1000)
    c = "000001"
    book["positions"][c] = dict(
        lots=[["2026-12-01", 100]],
        cost=1000,
        mark=10,
        entry=10,
        sector="设备",
        name="样本",
        start=0,
    )
    terms = None

    async def events(*args):
        return deepcopy(terms)

    paper = NS(action_events=events)
    await refresh(paper, book, "2026-12-03")
    assert unresolved(book)
    del book["positions"][c]
    terms = [
        dict(
            ex_date="2026-12-03",
            dividend_per_share=0.5,
            per_share_bonus=0.1,
            listing_date="2026-12-07",
            pay_date="2026-12-08",
        )
    ]
    await refresh(paper, book, "2026-12-04")
    assert book["dividendReceivable"] == 50 and book["cash"] == 1000
    assert book["positions"][c]["lots"] == [["9999-12-31", 10]]
    await refresh(paper, book, "2026-12-08")
    await refresh(paper, book, "2026-12-08")
    assert (
        book["cash"] == 1050
        and book["dividendReceivable"] == 0
        and book["positions"][c]["lots"] == [["2026-12-06", 10]]
    )


def test_model_refuses_unknown_position_and_does_not_publish_orders():
    bogus = Decision.model_validate(
        dict(
            market="",
            cashReason="留现金",
            risks="",
            ideas=[
                dict(
                    code="999999",
                    action="入场",
                    weight=0.2,
                    reason="测试",
                    pricedIn="待核",
                    invalidation="终止",
                    replacement="无",
                )
            ],
        )
    )
    with pytest.raises(ValueError):
        reviewed(
            "A03",
            [dict(code="000001", sector="设备")],
            {},
            10000,
            "2026-12-02",
            lambda *_: bogus,
        )


def test_switch_freezes_predecessor_and_reuses_independent_successor(tmp_path):
    now = datetime(2026, 12, 2, 20, tzinfo=ZONE)
    ctl.start_release(tmp_path, "A03", now, replace_account="A03/managed")
    assert ctl.control_state(tmp_path)["A03/managed"]["state"] == "PAUSED"
    assert "A03/fixed" not in ctl.control_state(tmp_path)
    assert ctl.successor(tmp_path, "A03")["book"] == new_book(10000)
    with pytest.raises(ValueError):
        ctl.start_release(tmp_path, "A07", now, replace_account="A03/fixed")


def test_current_events_exclude_future_edits_and_false_mentions():
    import sqlite3
    from finscope_market_data.paper.opportunity_intraday import news_since

    with sqlite3.connect(":memory:") as db:
        db.executescript("""CREATE TABLE news_report(id,title,published_at,first_seen_at);
                            CREATE TABLE news_report_version(report_id,title,detected_at,version);""")
        db.execute(
            "INSERT INTO news_report VALUES('n','',?,?)",
            ("2026-12-02T10:00", "2026-12-02T10:01"),
        )
        for title, at, version in [
            ("样本公司签订供货合同", "10:01", 1),
            ("样本公司终止合同", "13:05", 2),
        ]:
            db.execute(
                "INSERT INTO news_report_version VALUES('n',?,?,?)",
                (title, "2026-12-02T" + at, version),
            )
        rows = news_since(
            db, "2026-12-02T09:30", "2026-12-02T10:30", {"样本公司": "000001"}
        )
        assert rows[0][1]["kind"] == "合同订单"
        rows = news_since(
            db, "2026-12-02T10:30", "2026-12-02T14:00", {"样本公司": "000001"}
        )
        assert rows[0][1]["kind"] in ("催化撤销", "重大不利")
