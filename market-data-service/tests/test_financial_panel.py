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
    result = analyze(root, prices, PanelQuery(**query), datetime(2026, 11, 24, 16))
    assert [x["n"] for x in result["series"]] == [0, 0, 3, 3, 3, 2, 2]
    assert result["groups"][0]["mean"] == pytest.approx(.01)
    assert result["groups"][2]["n"] == 4
    assert result["correlations"][1][2]["rho"] == pytest.approx(1)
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
