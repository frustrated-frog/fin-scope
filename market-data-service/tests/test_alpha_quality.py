from types import SimpleNamespace
from finscope_market_data.paper.alpha_quality import quality_rows
from finscope_market_data.paper.alpha_backfill import supplemental_window


def test_fundamentals_require_known_close_and_same_day_valuation():
    calls = []

    def report(c, t):
        calls.append(t)
        return dict(profit=0.11, roe=0.03, revenue=0.02, period="2026-06-30")

    hist = SimpleNamespace(
        valuations={"2026-09-10": {"600001": ("股票", 1, 20, 1), "600002": ("ST公司", 1, 10, 1)}},
        report=report,
    )
    groups = [(0, "行业", True, [("600001",), ("600002",)])]
    assert [r[1] for r in quality_rows(hist, "2026-09-10", groups)] == ["600001"]
    assert all(x == "2026-09-10T15:00:00" for x in calls)
    assert not quality_rows(hist, "2026-09-11", groups)


def test_supplement_requires_complete_aligned_window():
    bars = [dict(open=10, close=11, high=12, low=9, volume=1200, amount=13000)] * 4
    assert supplemental_window(bars[:3], 10) == (None, None)
    assert supplemental_window(bars, 9) == (None, None)
    ok, b = supplemental_window(bars, 10)
    assert ok and b.open == 10 and b.volume == 1200


def test_preceding_close_basis_is_required_for_large_adjustment():
    bars = [dict(open=10, close=11, high=12, low=9, volume=1200, amount=13000)] * 4
    assert supplemental_window(bars, 9.5) == (None, None)
    archive = dict(previousQfqClose=19, previousRawClose=20, bars=bars)
    ok, b = supplemental_window(archive, 9.5)
    assert ok and b.open == 9.5 and b.volume == 1200
    assert supplemental_window(archive, 9.3) == (None, None)
