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


def test_contract_price_confirmation_is_the_only_control_difference():
    rows = {str(i): dict(order_event="NEW", return_1=change, avg_amount_20=1e8)
            for i, change in enumerate((-.015, .01, .08, -.09))}
    assert decision(cross_mechanisms._contracts, rows) == ["1"]
    assert decision(cross_mechanisms._contracts, rows, True) == ["0", "1"]
