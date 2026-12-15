from datetime import datetime
import sqlite3
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_contracts, cross_flows, cross_mechanisms, cross_migration
from finscope_market_data.paper.alpha_daily import save

DAYS = ["2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14"]
DAY = DAYS[-1]
CODE = "600001"
MEMBERS = {"SH:600001": dict(code=CODE, name="样本公司")}
TITLE = "样本公司：签订光伏供货合同"


def decision(strategy, rows, control=False, positions=None):
    return strategy(dict(rows=rows, positionDetails=positions or {}, control=control,
                         rawCloses=dict.fromkeys(rows, 10.), equity=10000.))["ranked"]


def test_six_day_windows_skip_today_missing_rows_and_post_decision_captures(tmp_path):
    folder = tmp_path / "strategy-trials" / "prospective-flow" / DAY
    folder.mkdir(parents=True)
    values = dict(zip(DAYS, [-3, -2, -1, 1, 2, 3, 9999]))
    stamp = datetime.fromisoformat(DAY + "T18:00:00+08:00")
    save(folder / f"{CODE}.json", dict(code=CODE, through=DAY, values=values, retrievedAt=stamp.isoformat(),
                                      source=cross_flows.SinaCapitalFlowProvider.provider_code))
    frame = {DAY: {CODE: {}, "600002": {}}}
    coverage = cross_flows.attach_prior(tmp_path, frame, DAYS, DAY, live_cutoff=stamp, length=6)[DAY]
    assert coverage == dict(complete=1, screened=2, dates=DAYS[:-1])
    assert frame[DAY][CODE]["prior_flows"] == [-3, -2, -1, 1, 2, 3]
    assert frame[DAY]["600002"]["prior_flows"] is None
    assert not cross_flows.usable(coverage)
    cross_flows.attach_prior(tmp_path, frame, DAYS, DAY, live_cutoff=stamp.replace(hour=17), length=6)
    assert frame[DAY][CODE]["prior_flows"] is None


def test_migration_compares_constant_members_against_both_market_windows():
    def sector(label, prior, recent, n=4):
        return {label + str(i): dict(industry=label, momentum_5=.01, avg_amount_20=100,
                                     prior_flows=[prior] * 3 + [recent] * 3) for i in range(n)}
    frame = sector("A", -2, 3) | sector("B", 3, 4) | sector("C", 0, -2) | sector("D", 1, 0)
    frame.update(sector("E", -10, 10, 3))
    shared = frame["A0"]
    report = cross_migration.attach(frame)
    assert report["members"] == 16 and len(report["sectors"]) == 4
    assert "migration" not in shared and "migration" not in frame["E0"]
    assert report["market"] == pytest.approx([.005, .015])
    assert decision(cross_mechanisms._migration, frame) == ["A0"]
    assert decision(cross_mechanisms._migration, frame, True) == ["B0", "A0"]
    assert cross_migration.attach(sector("A", -2, 3)) is None


def test_contract_archive_uses_latest_of_three_clocks_and_excludes_late_updates(tmp_path):
    database = tmp_path / "news.db"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE news_report(id TEXT,provider_code TEXT,published_at TEXT,first_seen_at TEXT)")
        db.execute("CREATE TABLE news_report_version(report_id TEXT,version INTEGER,title TEXT,detected_at TEXT)")
        early, late = DAY + "T10:00:00", DAY + "T15:00:01"
        for key, clocks in enumerate(((early, early, early), (late, early, early), (early, late, early),
                                      (early, early, late))):
            db.execute("INSERT INTO news_report VALUES(?,?,?,?)", (str(key), "SOURCE", *clocks[:2]))
            db.execute("INSERT INTO news_report_version VALUES(?,?,?,?)", (str(key), 1, TITLE, clocks[2]))
        db.execute("INSERT INTO news_report_version VALUES(?,?,?,?)", ("0", 2, "样本公司：合同终止", late))
    save(tmp_path / "alpha-news-source.json", dict(path=str(database)))
    archive = cross_contracts.load(tmp_path, DAYS, DAY, DAY)
    audit = cross_contracts.evidence(archive, DAYS, DAY, MEMBERS)
    assert len(audit["events"]) == 1 and not audit["blocked"]
    assert audit["events"][0]["reports"] == 1 and audit["events"][0]["id"] == "0"
    with pytest.raises(ValueError, match="新闻版本"):
        cross_contracts.evidence(SimpleNamespace(rows=[]), DAYS, DAY, MEMBERS)


def test_contract_duplicates_exclusions_corrections_and_cancellation():
    def event(key, title=TITLE, d=DAY, version=1):
        stamp = d + "T11:00:00"
        return (key, version, title, "NEWS", stamp, stamp)

    def audit(*items):
        return cross_contracts.evidence(SimpleNamespace(rows=list(items)), DAYS, DAY, MEMBERS)

    today = event("a")
    report = audit(today, event("b"))
    assert len(report["events"]) == 1 and report["events"][0]["reports"] == 2
    assert not audit(event("x", "样本公司：预中标工程项目"))["events"]
    assert not audit(event("x", "样本公司：签订供货框架合同"))["events"]
    assert not audit(event("x", version=2))["events"]
    assert audit(event("old", d=DAYS[-2]), today)["events"][0]["reason"]
    risk = audit(today, event("b", "样本公司：合同终止"))
    assert cross_contracts.attach({}, risk)[CODE]["order_event"] == "BLOCKED"
    assert risk["events"][0]["reason"]
    position = dict(stale=False, price=10., averageCost=10., holdingCalendarDays=2)
    assert decision(cross_mechanisms._contracts, {}, positions={CODE: position}) == [CODE]
    assert not decision(cross_mechanisms._contracts, cross_contracts.attach({}, risk), positions={CODE: position})


@pytest.mark.parametrize("title", [
    "拟与某客户签订销售合同", "子公司预计下月签署供货合同", "中标项目补充协议总金额上调",
    "近期合计中标三个项目", "7至8月中标三个铁路项目", "自7月17日起与客户签订销售合同",
    "子公司中标多项重大项目",
])
def test_contract_headlines_exclude_proposals_amendments_and_periodic_totals(title):
    names = {"样本公司": CODE}
    assert cross_contracts.subject("样本公司：" + title, names) == (None, None)
    assert cross_contracts.subject("样本公司：补充公告，合同终止", names) == (CODE, "重大不利")
    assert cross_contracts.subject("样本公司：子公司中标铁路项目", names) == (CODE, "合同订单")


def test_contract_price_confirmation_is_the_only_control_difference():
    rows = {str(i): dict(order_event="NEW", return_1=change, avg_amount_20=1e8)
            for i, change in enumerate((-.015, .01, .08, -.09))}
    assert decision(cross_mechanisms._contracts, rows) == ["1"]
    assert decision(cross_mechanisms._contracts, rows, True) == ["0", "1"]


def test_live_order_feed_distinguishes_no_events_and_no_source(tmp_path, monkeypatch):
    from finscope_market_data.paper import cross_live
    panel = SimpleNamespace(index=dict.fromkeys(DAYS), members={DAY: MEMBERS})
    signal = "CONTRACTS_V1"
    rows, error, evidence = cross_live.dated_inputs(tmp_path, signal, panel, DAY, {CODE: {}})
    assert not rows and "新闻版本" in error and not evidence
    stamp = DAY + "T13:00:00"
    unseen = SimpleNamespace(rows=[("z", 1, "其他企业：签订销售合同", "NEWS", stamp, stamp)])
    monkeypatch.setattr(cross_contracts, "load", lambda *a: unseen)
    rows, error, evidence = cross_live.dated_inputs(tmp_path, signal, panel, DAY, {CODE: {}})
    assert not rows and error is None and evidence["contracts"]["events"] == []


def test_live_migration_rejects_undercovered_industries_even_with_complete_feed(tmp_path, monkeypatch):
    from finscope_market_data.paper import cross_live
    panel = SimpleNamespace(index=dict.fromkeys(DAYS))
    frame = {CODE: dict(industry="能源", avg_amount_20=1e8, prior_flows=[1] * 6)}

    async def complete(*args, length):
        assert length == 6
        return dict(complete=1, screened=1, dates=DAYS[:-1])

    monkeypatch.setattr(cross_flows, "prospective", complete)
    rows, error, evidence = cross_live.dated_inputs(tmp_path, "MIGRATION_V1", panel, DAY, frame)
    assert "可比较行业" in error and not rows
    assert evidence["flowCoverage"]["day"] == DAY


def test_forward_targets_compare_only_matching_evidence_and_decision_dates():
    from finscope_market_data.paper.cross_job import dated_plan
    plan = dict(asOf=DAY, day="2026-12-15")
    evidence = dict(day=DAY, contracts=dict(events=[]))
    main = dict(crossTargets={CODE: .3}, crossPlan=plan, signalEvidence=evidence)
    other = dict(main, crossTargets={})
    books = {True: (2, other), False: (1, main)}
    assert dated_plan(books) == dict(evidence, version=1, targetDay=plan["day"], weights={CODE: .3},
                                     control=dict(version=2, weights={}))
    other["crossPlan"] = dict(plan, day="2026-12-16")
    assert "control" not in dated_plan(books)
    other["crossPlan"] = plan
    other["signalEvidence"] = dict(day=DAY, contracts=dict(events=[CODE]))
    assert "control" not in dated_plan(books)
    main["crossPlan"] = dict(plan, asOf=DAYS[-2])
    assert dated_plan(books) is None


def test_frozen_news_rechecks_the_screen_without_reading_later_duplicates(monkeypatch):
    entry = dict(code=CODE, reason="未通过当日行情与流动性初筛", reports=2, at=DAY + "T11:00:00",
                 published=DAY + "T10:00:00")
    audit = dict(events=[entry], blocked=[], since=DAYS[-2] + "T15:00:00", cutoff=DAY + "T15:00:00", feeds=["a"])
    panel = SimpleNamespace(index=DAYS, days=[DAY], rows=lambda d: {CODE: {}})
    selection = SimpleNamespace(sessions={DAY: {}}, apply=lambda rows, d: rows)
    monkeypatch.setattr(cross_contracts, "load", lambda *_: pytest.fail("不得混用后补新闻"))
    frames = cross_contracts.schedule(panel, selection, frozen={DAY: audit})
    assert frames[DAY][CODE]["order_event"] == "NEW" and entry["reason"]
    assert selection.sessions[DAY]["contracts"]["events"][0]["reports"] == 2
    entry["at"] = DAY + "T15:00:01"
    with pytest.raises(ValueError, match="新闻时点无效"):
        cross_contracts.schedule(panel, selection, frozen={DAY: audit})
    with pytest.raises(ValueError, match="缺少"):
        cross_contracts.schedule(panel, selection, frozen={})
