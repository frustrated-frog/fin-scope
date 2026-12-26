import importlib.util
from pathlib import Path
from xml.etree import ElementTree

import pytest

spec = importlib.util.spec_from_file_location("earnings_path", Path(__file__).parents[1] / "scripts/review_earnings_path.py")
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)


def test_daily_lead_compares_cumulative_returns_and_excluded_years_keep_their_original_opening_wealth():
    days = ["2021-12-31", "2022-01-04", "2022-12-30", "2023-01-04", "2023-12-29", "2024-01-02"]
    nav = [1., 1.2, 1.1, 1.15, .99, 1.089]
    fund = [1., 1.1, 1.08, 1.15, 1., 1.05]
    result = analysis.review(days, nav, fund, fund)
    assert result["ahead"] == 3 and result["days"] == 5
    assert result["boundaries"] == [0, 2, 4, 5]
    assert result["years"]["2023"][0] == pytest.approx(-.10)
    assert result["without"]["2023"][0] == pytest.approx(.21)


@pytest.mark.parametrize("nav", [[1., 0.], [1., float("nan")], [1.], [1.1, 1.]])
def test_path_rejects_missing_non_finite_or_unanchored_wealth(nav):
    with pytest.raises(ValueError, match="曲线"):
        analysis.review(["2021-12-31", "2022-01-04"], nav, [1., 1.], [1., 1.])


def test_chart_reproduces_a_complete_path_and_never_clips_out_of_range_drawdowns():
    days = [f"{year}-12-30" for year in range(2021, 2027)]
    fund = [1.] * len(days)
    nav = [1., .95, 1., 1.1, 1., 1.01]
    root = ElementTree.fromstring(analysis.chart(days, nav, fund, fund, "a" * 64))
    text = " ".join(root.itertext())
    assert "2024 年相差 +10.00 个百分点" in text
    assert "累计领先 2 天" in text
    assert not root.findall(".//{*}script")
    with pytest.raises(ValueError, match="坐标"):
        analysis.chart(days, [*nav[:-1], .50], fund, fund, "a" * 64)
