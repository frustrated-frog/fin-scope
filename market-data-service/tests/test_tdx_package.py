from concurrent.futures import ThreadPoolExecutor
from datetime import date
import io
import struct
import time
import zipfile

import pandas as pd
import pytest

from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.tdx_package import TdxDailyPackageService
from finscope_market_data.breadth import MarketBreadthService

DAY = date(2026,10,12)


def package(day=DAY, missing_market=None, malformed_sequence=False, *, volume=123456, sh_code='600519', high=12):
    result = io.BytesIO()
    with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as archive:
        for market, code, closing in [('sh',sh_code,11),('sz','000001',9),('bj','920002',10)]:
            if market == missing_market:
                continue
            cod = bytearray(150)
            cod[:6] = code.encode()
            struct.pack_into('<H',cod,32,3 if malformed_sequence else 0)
            name = '样本'.encode('gbk')
            cod[40:40+len(name)] = name
            bars = bytearray(512)
            struct.pack_into('<5d',bars,4,10,10,high,8,closing)
            struct.pack_into('<Q',bars,56,volume)
            struct.pack_into('<d',bars,72,345678.9)
            suffix = day.strftime('%y%m%d')
            archive.writestr(f'{market}{suffix}.cod',cod)
            archive.writestr(f'{market}{suffix}.md1',bars)
    return result.getvalue()


def test_real_binary_layout_preserves_units_and_exchanges():
    rows = TdxDailyPackageService.parse(package(),DAY)
    assert len(rows) == 3
    assert all(row.is_a_share for row in rows)
    assert rows[0].volume == 123456
    assert rows[0].amount == 345678.9
    assert rows[0].change_pct == pytest.approx(10)
    assert rows[1].change_pct == pytest.approx(-10)


@pytest.mark.parametrize("code,expected", [("000300", True), ("510300", True), ("510500", False)])
def test_research_session_adds_only_the_dated_benchmarks_to_the_stock_reader(code, expected):
    data = package(sh_code=code)
    stocks = TdxDailyPackageService.parse(data, DAY, a_shares_only=True)
    study = TdxDailyPackageService.parse_research_session(data, DAY)
    assert all(r.is_a_share for r in stocks)
    assert [r for r in study if r.is_a_share] == stocks
    assert any(r.symbol.code == code for r in study) is expected


@pytest.mark.parametrize("code", ["510300", "510880", "512890", "600519", "000300", "510500"])
def test_style_benchmarks_never_include_unrelated_series(code):
    rows = TdxDailyPackageService.parse_style_references(package(sh_code=code), DAY)
    expected = [("SH", code)] if code in ("510300", "510880", "512890") else []
    assert [(r.symbol.market.value, r.symbol.code) for r in rows] == expected


def test_traded_closes_keep_market_identity_and_require_positive_volume():
    parse = TdxDailyPackageService.parse_traded_closes
    assert parse(package(), DAY) == {"SH": {"600519": 11}, "SZ": {"000001": 9}, "BJ": {"920002": 10}}
    assert parse(package(volume=0), DAY) == {"SH": {}, "SZ": {}, "BJ": {}}
    assert parse(package(sh_code="510300"), DAY)["SH"] == {}


@pytest.mark.parametrize("read", [TdxDailyPackageService.parse, TdxDailyPackageService.parse_traded_closes])
@pytest.mark.parametrize("content", [
    b"html", package(missing_market="bj"), package(malformed_sequence=True), package(high=9),
    package(sh_code="60051x"), package(day=date(2026, 10, 9)),
])
def test_corrupt_or_partial_archive_is_rejected(content, read):
    with pytest.raises(ProviderError):
        read(content, DAY)


def test_date_specific_member_names_prevent_wrong_day_payload():
    with pytest.raises(ProviderError):
        TdxDailyPackageService.parse(package(),date(2026,10,9))


def test_concurrent_requests_download_once_and_cache_atomically(tmp_path):
    calls = []
    def download(day):
        calls.append(day)
        time.sleep(0.01)
        return package(day)
    service = TdxDailyPackageService(tmp_path,download=download,minimum_a_shares=3)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(service.fetch,[DAY]*4))
    assert len(calls) == 1
    assert all(len(rows) == 3 for rows in results)
    assert [path.name for path in tmp_path.iterdir()] == ['20261012.zip']


def test_cache_has_count_and_space_limits_and_preserves_unrelated_files(tmp_path):
    (tmp_path/'user-note.txt').write_text('keep')
    service = TdxDailyPackageService(tmp_path,download=package,max_packages=2,minimum_a_shares=3)
    for number in (8,9,12):
        service.fetch(date(2026,10,number))
    assert sorted(path.name for path in tmp_path.glob('*.zip')) == ['20261009.zip','20261012.zip']
    assert (tmp_path/'user-note.txt').read_text() == 'keep'
    service.max_cache_bytes = 1
    service._prune()
    assert not list(tmp_path.glob('*.zip'))


def test_failed_download_never_creates_cache(tmp_path):
    service = TdxDailyPackageService(tmp_path,download=lambda _:b'bad',minimum_a_shares=3)
    with pytest.raises(ProviderError):
        service.fetch(DAY)
    assert not list(tmp_path.iterdir())


def test_official_breadth_is_available_without_live_sources_or_calendar():
    def fail(*args):
        raise RuntimeError('online unavailable')
    service = MarketBreadthService(tdx_loader=lambda day:TdxDailyPackageService.parse(package(day),day),
        eastmoney_loader=fail,sina_loader=fail,calendar_loader=fail,
        limit_up_loader=fail,limit_down_loader=fail,today_provider=lambda:date(2026,10,13))
    result = service.fetch(DAY)
    assert result.source_family == 'TDX'
    assert result.valid_count == 3
    assert result.advance_count == result.decline_count == result.flat_count == 1
    assert result.total_amount == pytest.approx(3*345678.9)
    assert result.quality_status == 'PARTIAL_FRESH'
