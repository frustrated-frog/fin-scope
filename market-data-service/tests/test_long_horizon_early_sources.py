from collections import Counter
from datetime import date

import pytest

from finscope_market_data.long_horizon import early_protocol as spec, early_sources as sources
from finscope_market_data.providers.research_history import early_valuation


def test_earlier_calendar_boundaries_include_the_2019_and_2020_amendments_only_in_the_archive():
    days = spec.sessions()
    assert days[0] == "2017-10-09" and days[-1] == "2021-12-31"
    assert Counter(d[:4] for d in days) == {"2017": 60, "2018": 243, "2019": 244, "2020": 243, "2021": 243}
    assert "2018-12-31" not in days and "2019-05-03" not in days and "2020-01-31" not in days
    assert days[days.index("2020-01-23") + 1] == "2020-02-03"
    assert spec.snapshots()[spec.QUALITY] == ("2019-02-28", "2018-02-28", "2019-01-31", spec.VALUE)
    assert len(spec.snapshots()) == 33
    assert Counter(k for k, d in sources.required()) == dict(reference=4, actions=4, valuation=47, income=21, cash=17)


def test_reference_calendar_allows_only_the_identified_etf_listing_and_halt():
    days = sources.reference_days("512890")
    assert days[0] == "2019-01-18" and days[-1] == "2021-12-31" and len(days) == 717
    prices = dict.fromkeys(days, .87)
    sources.validate("reference", "512890", prices)
    for bad in (dict(prices, **{"2021-10-22": .8}), dict(prices, **{days[1]: 0})):
        with pytest.raises(ValueError, match="历史基准"):
            sources.validate("reference", "512890", bad)
    with pytest.raises(ValueError, match="历史基准"):
        sources.validate("reference", "510300", prices)
    with pytest.raises(ValueError, match="错期"):
        sources.validate("actions", "2019", [{"ex": "2019-05-02", "cash": 1, "shares": 0}])


async def test_one_monthly_section_has_both_ranking_and_estimate_inputs(tmp_path):
    class Http:
        async def get_json(self, provider, url, params):
            assert params["columns"].endswith("PS_TTM,PE_TTM,PCF_OCF_TTM,PB_MRQ")
            row = dict(SECUCODE="300001.SZ", TRADE_DATE=spec.VALUE, PE_TTM=-16,
                       PS_TTM=1, PCF_OCF_TTM=2, PB_MRQ=3, TOTAL_MARKET_CAP=4)
            return dict(success=True, result=dict(count=1, pages=1, data=[row]))

    rows = await early_valuation(Http(), date.fromisoformat(spec.VALUE))
    assert rows == {"300001": [4, 1, -16, 2, 3]}
    with pytest.raises(ValueError, match="不完整"):
        sources.validate("valuation", spec.VALUE, rows)


async def test_reference_pages_overlap_but_do_not_use_adjusted_values_and_conflicts_are_rejected(monkeypatch):
    async def page(self, symbol, end, count):
        assert symbol.prefixed_code == "sh000300"
        return [["2019-12-30", "1", "2.45"], ["2019-12-31", "1", "2.58" if end.year == 2019 else "2.55"]]

    monkeypatch.setattr(sources.TencentDailyBarProvider, "_page", page)
    with pytest.raises(ValueError, match="跨页"):
        await sources.reference(object(), "000300")

    async def late(self, symbol, end, count):
        return [["2020-01-02", "1", "1"]]

    monkeypatch.setattr(sources.TencentDailyBarProvider, "_page", late)
    with pytest.raises(ValueError, match="截止"):
        await sources.reference(object(), "000300")


async def test_frozen_input_retry_is_read_only_and_detects_changed_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "required", lambda: [("reference", "000300")])
    calls = []

    async def request(http, kind, stamp):
        calls.append(stamp)
        return dict.fromkeys(spec.sessions(), 100.)

    monkeypatch.setattr(sources, "fetch", request)
    await sources.collect(tmp_path)
    await sources.collect(tmp_path)
    assert calls == ["000300"] and len(sources.load(tmp_path)[1]) == 1
    path = sources.path(tmp_path, "reference", "000300")
    path.write_text(path.read_text().replace("100.0", "999.0", 1))
    with pytest.raises(ValueError, match="摘要"):
        await sources.collect(tmp_path)
