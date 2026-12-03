from datetime import datetime
import json

import pytest

from finscope_market_data.panel_statistics import analyze
from finscope_market_data.research_panel import PanelQuery


class Prices:
    def __init__(self, dates):
        self.dates = dates

    def daily_bar_revision(self):
        return 1

    def research_prices(self, symbols, first, last):
        all_bars = {}
        for key in symbols:
            rate = {"SH:000300": 0, "SH:600001": .01, "SZ:000002": .02, "SZ:000003": .03}[key]
            all_bars[key] = {d: (100 * (1 + rate) ** i, 100 * (1 + rate) ** (i + 1), "QFQ", 10)
                             for i, d in enumerate(self.dates)}
        if "SZ:000003" in all_bars:
            all_bars["SZ:000003"].pop(self.dates[-2])
        return all_bars


@pytest.fixture
def sample(tmp_path):
    dates = ["2026-11-" + str(n) for n in (16, 17, 18, 19, 20, 23, 24)]
    members = [dict(code=c, name=c, factors={"momentum_5": i, "relative_momentum_20": i},
                    sources=["LIMIT_UP"]) for i, c in enumerate(("600001", "000002", "000003"))]
    source = tmp_path / "discovery-research"
    source.mkdir()
    (source / f"{dates[0]}.json").write_text(json.dumps(dict(as_of_date=dates[0],
        retrieved_at=dates[1] + "T11:00:00", candidates=members)))
    events = tmp_path / "discovery-events"
    events.mkdir()
    for day, status in [(dates[4], "COMPLETE"), (dates[3], "PARTIAL")]:
        (events / f"{day}.json").write_text(json.dumps(dict(as_of_date=day, status=status,
            retrieved_at=day + "T15:30:00", members=members + members)))
    return tmp_path, Prices(dates), dict(start=dates[0], end=dates[-1], radius=1, window=5)


def test_panel_uses_first_known_membership_and_complete_event_windows(sample):
    root, prices, query = sample
    result = analyze(root, prices, PanelQuery(**query, feature="return_1"), datetime(2026, 11, 24, 16))
    assert [x["n"] for x in result["series"]] == [0, 0, 3, 3, 3, 2, 2]
    assert result["groups"][0]["mean"] == pytest.approx(.01)
    assert result["groups"][2]["n"] == 3
    assert result["correlations"][0][0]["rho"] == pytest.approx(1)
    assert result["correlations"][1][2]["rho"] is None
    events = result["events"]
    assert events["eligible"] == 3 and events["covered"] == ["2026-11-20"]
    assert [x["caar"] for x in events["curve"]] == pytest.approx([.015, .03, .045])
    assert [x["car"] for x in events["observations"]] == pytest.approx([.03, .06])
    assert sum(result["distribution"]["bins"]) == result["distribution"]["n"] == 13


def test_fixed_unpublished_pool_and_market_filter(sample):
    root, prices, args = sample
    now = datetime(2026, 11, 24, 16)
    missing = analyze(root, prices, PanelQuery(**args, poolDay="2026-11-19"), now)
    assert missing["stocks"] == 0 and not missing["events"]["curve"]
    single = analyze(root, prices, PanelQuery(**args, poolDay="2026-11-16", market="SH"), now)
    assert single["stocks"] == 1 and single["events"]["eligible"] == 1
    assert all(cell["rho"] is None for row in single["correlations"] for cell in row)


def test_dated_valuation_financial_revisions_and_reaction_sessions(sample, monkeypatch):
    from finscope_market_data.research_archive import DB_NAME, save
    from finscope_market_data.research_fundamentals import FinancialHistory
    root, prices, args = sample
    db = root / DB_NAME
    names = ["600001", "000002", "000003"]
    rows = [(code, "样本" + code, 1000., 10. + i, 1.) for i, code in enumerate(names)]
    for day in prices.dates:
        save(db, "valuation", day, rows, day + "T20:00:00")
    save(db, "valuation", prices.dates[-1], [], "2026-12-01T12:00:00")
    release = ("600001", "行业样本", "2026-11-18", "2026-11-18", .05, .12, .02)
    save(db, "filing", "2026-09-30", [release], "2026-11-19T12:00:00")
    revised = (*release[:3], "2026-11-23", .03, .11, -.02)
    save(db, "filing", "2026-09-30", [revised], "2026-11-24T12:00:00")
    save(db, "filing", "2026-09-30", [release], "2026-11-25T12:00:00")
    hist = FinancialHistory(root, args["start"], args["end"])
    assert hist.report("600001", "2026-11-18T15:00:00") is None
    assert hist.report("600001", "2026-11-23T09:30:00")["roe"] == .05
    assert hist.report("600001", "2026-11-24T09:30:00")["roe"] == .03
    assert len(hist.versions) == 2
    monkeypatch.setattr(FinancialHistory, "industries", lambda self, day: {"600001": "机械"})
    query = PanelQuery(**args, universe="VALUATION", horizon=5, feature="pe", event="EARNINGS", earnings="GROWTH")
    result = analyze(root, prices, query, datetime(2026, 11, 24, 16))
    assert result["series"][0]["eligible"] == 0 and result["series"][1]["eligible"] == 3
    assert sorted((r["industry"] or "") for r in result["crossSection"]["rows"]) == ["", "", "机械"]
    json.dumps(result, default=str, allow_nan=False)
    assert result["groups"][0]["mean"] == pytest.approx(1.01 ** 5 - 1)
    assert result["groups"][2]["n"] == 0
    assert result["factorStudy"]["comparisons"]["INDUSTRY"][5][0]["n"] == 0
    assert [(e["day"], e["profit"]) for e in result["events"]["observations"]] == [("2026-11-19", .02)]
    assert all(x["mean"] is None for x in result["factorStudy"]["comparisons"]["POOL"][20])


def test_missing_valuation_date_cannot_supply_a_new_rolling_universe(sample):
    from finscope_market_data.research_archive import DB_NAME, save
    root, prices, args = sample
    day = prices.dates[0]
    save(root / DB_NAME, "valuation", day, [("600001", "样本", 1000, 10, 2)], day + "T19:00:00")
    result = analyze(root, prices, PanelQuery(**args, universe="VALUATION"), datetime(2026, 11, 24, 16))
    assert [r["eligible"] for r in result["series"]] == [0, 1, 0, 0, 0, 0, 0]
    assert result["crossSection"]["rows"] == []
    assert [r["day"] for r in result["factorStudy"]["timeline"]] == prices.dates
    assert result["factorStudy"]["timeline"][-1]["nav"] == [None, None, None]
    fixed = analyze(root, prices, PanelQuery(**args, universe="VALUATION", poolDay=day), datetime(2026, 11, 24, 16))
    assert len(fixed["crossSection"]["rows"]) == 1 and fixed["series"][-1]["eligible"] == 1


def test_explicit_filing_dates_can_cover_older_quarters():
    from datetime import date
    from finscope_market_data.research_archive import quarter_ends

    end = date(2025, 9, 29)
    chosen = quarter_ends(end, date(2023, 12, 31))
    assert chosen[0] == date(2025, 6, 30)
    assert chosen[-1] == date(2023, 12, 31)
    assert len(chosen) == 7
    assert quarter_ends(end) == chosen[:5]
