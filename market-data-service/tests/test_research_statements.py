from finscope_market_data.research_archive import DB_NAME, save
from finscope_market_data.research_statements import StatementHistory


def test_quarters_use_visible_vintages_and_adjacent_cumulative_periods(tmp_path):
    path = tmp_path / DB_NAME
    def store(field, period, at, value):
        save(path, field, period, [("600001", at, at, value)], at + "T23:59:59")

    store("totalAssets", "2025-12-31", "2026-03-15", 80)
    store("totalAssets", "2026-03-31", "2026-04-25", 100)
    store("netProfit", "2026-03-31", "2026-04-25", 8)
    store("operatingCashFlow", "2026-06-30", "2026-08-10", -2)
    store("netProfit", "2026-06-30", "2026-08-12", 20)
    store("netProfit", "2026-03-31", "2026-09-15", 9)
    history = StatementHistory(tmp_path, ["600001"], "2026-10-01")
    quarters = history.quarters("600001", "2026-08-11")
    assert quarters[0] == dict(period="2026-06-30", assetsStart=100, assetsEnd=None,
                               netProfit=None, operatingCashFlow=None)
    assert quarters[1] == dict(period="2026-03-31", assetsStart=80, assetsEnd=100,
                               netProfit=8, operatingCashFlow=None)
    assert history.quarters("600001", "2026-09-14")[0]["netProfit"] == 12
    assert history.quarters("600001", "2026-09-16")[0]["netProfit"] == 11
    assert not history.quarters("600001", "2026-01-01")


def test_quality_uses_four_quarters_matched_assets_and_cash_flow_applicability():
    from finscope_market_data.research_statements import quality_factors
    from pytest import approx
    quarters = [dict(assetsStart=100, assetsEnd=120, netProfit=p, operatingCashFlow=3) for p in (2, -1, 0, 4)]
    assert quality_factors(quarters, "电子") == approx(dict(cash_conversion_ttm=2.4, cash_roa_ttm=12/110,
        accruals_to_assets=-7/110, profitable_quarters=2, asset_growth_yoy=.2))
    assert quality_factors(quarters, "银行")["cash_roa_ttm"] is None
    assert quality_factors(quarters, None)["profitable_quarters"] == 2
    quarters[0]["netProfit"] = -2.995
    assert quality_factors(quarters, "电子")["cash_conversion_ttm"] is None
    quarters[-1]["netProfit"] = None
    assert quality_factors(quarters, "电子")["profitable_quarters"] is None
    assert quality_factors(quarters, "电子")["cash_roa_ttm"] == approx(12/110)
