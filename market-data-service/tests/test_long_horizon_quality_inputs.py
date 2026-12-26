from datetime import date
import json

import pytest

from finscope_market_data.long_horizon import protocol, quality_inputs as inputs
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.research_history import URL, partition, quality_partition

DAY = date(2020, 9, 30)


def row(symbol="600519.SH", **overrides):
    return dict(dict(SECUCODE=symbol, ORG_TYPE="通用", CURRENCY="CNY", REPORT_DATE=str(DAY),
                     NOTICE_DATE="2020-10-28 00:00:00", UPDATE_DATE="2021-10-27 00:00:00",
                     NETPROFIT=40, TOTAL_OPERATE_INCOME=210, NETCASH_OPERATE=-50,
                     SECURITY_NAME_ABBR="样本", TRADE_DATE=str(DAY), TOTAL_MARKET_CAP=503,
                     PS_TTM=2, PE_TTM=-12, PB_MRQ=3, PCF_OCF_TTM="-"), **overrides)


class Pages:
    def __init__(self, *items):
        self.items = items
        self.calls = []

    async def get_json(self, name, url, *, params):
        self.calls.append(params)
        assert name == "EASTMONEY_RESEARCH" and url == URL
        page = params["pageNumber"]
        if not self.items:
            return {"success": False}
        item = self.items[page - 1]
        return dict(success=True, result=dict(pages=len(self.items), count=len(self.items), data=[item]))


async def test_statement_scope_vintage_and_original_imports_are_distinct():
    client = Pages(row(), row("300001.SZ", NOTICE_DATE=None), row("920002.BJ"))
    result = await quality_partition(client, "income", DAY)
    assert result == {"600519": ["2020-10-28", "2021-10-27", "通用", 210., 40.],
                      "300001": [None, "2021-10-27", "通用", 210., 40.]}
    assert [c["pageNumber"] for c in client.calls] == [1, 2, 3]
    first = client.calls[0]
    assert first["reportName"] == "RPT_F10_FINANCE_GINCOME"
    assert 'CURRENCY="CNY"' in first["filter"] and "TOTAL_OPERATE_INCOME" in first["columns"]
    assert await partition(client, "netProfit", DAY) == [("600519", "2020-10-28", "2021-10-27", 40.)]
    assert await quality_partition(client, "cash", DAY) == {
        "600519": ["2020-10-28", "2021-10-27", "通用", -50.], "300001": [None, "2021-10-27", "通用", -50.]}
    assert "NETCASH_OPERATE" in client.calls[-1]["columns"]
    assert client.calls[-1]["reportName"] == "RPT_F10_FINANCE_GCASHFLOW"


async def test_price_ratios_are_signed_and_never_change_original_valuations():
    http = Pages(row())
    assert await quality_partition(http, "ratios", DAY) == {"600519": [503., 2., -12., None]}
    assert http.calls[0]["filter"] == "(TRADE_DATE='2020-09-30')"
    assert "PCF_OCF_TTM" in http.calls[0]["columns"]
    assert await partition(http, "valuation", DAY) == [("600519", "样本", 503., -12., 3.)]
    assert "PCF_OCF_TTM" not in http.calls[-1]["columns"]


async def test_invalid_period_duplicates_scope_and_failed_feed_cannot_publish(tmp_path):
    for client in [Pages(row(REPORT_DATE="2019-09-30")), Pages(row(), row()), Pages(row(CURRENCY="HKD"))]:
        with pytest.raises(ValueError):
            await inputs.collect_one(tmp_path, client, "income", str(DAY))
    assert not inputs.location(tmp_path, "income", str(DAY)).exists()
    with pytest.raises(ProviderError):
        await quality_partition(Pages(), "cash", DAY)
    with pytest.raises(ValueError):
        await quality_partition(Pages(row()), "anything", DAY)


async def test_retries_bound_restarts_and_local_tampering_are_visible(tmp_path, monkeypatch):
    attempts = []

    async def flaky(*args):
        attempts.append(1)
        if len(attempts) < 2:
            raise ProviderError("TIMEOUT", "retry")
        return {"600519": [1., 2., 3., -4.]}

    async def sleep(seconds):
        assert seconds == 4

    monkeypatch.setattr(inputs, "quality_partition", flaky)
    monkeypatch.setattr(inputs.asyncio, "sleep", sleep)
    for _ in range(2):
        await inputs.collect_one(tmp_path, None, "ratios", str(DAY))
    assert len(attempts) == 2
    path = inputs.location(tmp_path, "ratios", str(DAY))
    monkeypatch.setattr(inputs, "needed", lambda _: [("ratios", str(DAY))])
    contents, sources = inputs.load(tmp_path, ())
    assert contents["ratios", str(DAY)]["600519"][-1] == -4.
    assert sources[0]["count"] == 1
    original = json.loads(path.read_text())
    original["result"]["600519"][0] = 42
    path.write_text(json.dumps(original))
    with pytest.raises(ValueError, match="校验"):
        await inputs.collect_one(tmp_path, None, "ratios", str(DAY))
    path.unlink()
    path.symlink_to("other")
    with pytest.raises(ValueError, match="截面"):
        await inputs.collect_one(tmp_path, None, "ratios", str(DAY))


@pytest.mark.parametrize("bad", [{}, {"100123": [1] * 4}, {"600519": [1] * 3},
                                 {"600519": [1, 1, 2, float("nan")]}, {"600519": [True] * 4}])
def test_reject_malformed_sections(bad):
    with pytest.raises(ValueError):
        inputs.validate(bad, "ratios")


def test_sector_lag_and_warmup_cover_calendar_boundaries_without_using_current_month():
    dates = protocol.dates()
    grid = inputs.snapshot_dates(dates)
    assert len(grid) == 60
    assert grid["2021-12-31"] == ("2021-11-30", "2020-11-30", "2021-10-29", "2020-10-30")
    assert len(inputs.needed(dates)) == 127
    assert inputs.periods("2022-04-29") == ("2020-09-30", "2019-12-31", "2019-09-30",
                                            "2018-12-31", "2018-09-30")
    for day, expected in (("2022-05-31", "2021-03-31"), ("2022-09-30", "2021-06-30"),
                          ("2022-10-31", "2021-06-30"), ("2022-11-30", "2021-09-30")):
        assert inputs.periods(day)[0] == expected
    with pytest.raises(ValueError, match="缺口"):
        inputs.snapshot_dates([d for d in dates if not d.startswith("2023-09")])
    with pytest.raises(ValueError, match="预热"):
        inputs.snapshot_dates(dates[80:])
