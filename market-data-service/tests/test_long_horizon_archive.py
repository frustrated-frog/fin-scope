from datetime import date
import json
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import archive, early_archive, early_protocol, forward_preflight
from finscope_market_data.long_horizon import market, price_cache, protocol, quality_archive
from finscope_market_data.overnight import opening_scan_replay
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.research_distributions import distributions
from finscope_market_data.research_calendar import FIRST, sessions
from finscope_market_data.research_archive import DB_NAME, save


def test_history_includes_2021_warmup_and_shares_complete_market_sessions_with_scans():
    days = list(sessions(FIRST, protocol.END))
    assert (days[0], days[-1], len(days)) == ("2021-09-01", "2026-12-25", 1288)
    assert len(protocol.signals(days)) == 60
    assert protocol.signals(days)[0] == "2021-12-31"
    assert protocol.signals(days)[-1] == "2026-11-30"
    assert list(sessions(date(2022, 1, 28), date(2022, 2, 7))) == ["2022-01-28", "2022-02-07"]
    assert list(sessions(date(2021, 9, 17), date(2021, 9, 22))) == ["2021-09-17", "2021-09-22"]
    with pytest.raises(ValueError):
        list(sessions(date(2021, 8, 31), date(2021, 9, 3)))
    assert list(opening_scan_replay.sessions(date(2022, 12, 30), date(2023, 1, 3))) == [
        "2022-12-30", "2023-01-03"]
    with pytest.raises(ValueError):
        protocol.dates(date(2022, 10, 5))


def test_atomic_archive_accepts_identical_retry_but_never_overwrites_or_follows_links(tmp_path):
    path = tmp_path / "20220104.zip"
    archive.publish(path, b"abc")
    archive.publish(path, b"abc")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        archive.publish(path, b"def")
    assert archive.read_package(path) == b"abc"
    link = tmp_path / "20220105.zip"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        archive.read_package(link)
    with pytest.raises(ValueError):
        archive.publish(link, b"abc")
    assert len(list(tmp_path.iterdir())) == 2


def test_daily_import_reuses_paper_copy_without_downloading_or_replacing_it(tmp_path, monkeypatch):
    day = "2022-01-04"
    original = tmp_path / "paper-cross-daily-packages" / "20220104.zip"
    archive.publish(original, b"real")
    checked = []
    monkeypatch.setattr(archive.TdxDailyPackageService, "parse_research_session",
                        lambda data, d: checked.append((data, d)))
    archive.quotes(tmp_path, [day, day], None)
    path = tmp_path / archive.FOLDER / "batches" / original.name
    assert checked == [(b"real", date.fromisoformat(day))]
    assert path.read_bytes() == original.read_bytes() == b"real"
    assert not path.samefile(original)
    with pytest.raises(ValueError, match="20220105"):
        market.prices(tmp_path, ["2022-01-05"])


@pytest.mark.parametrize("pools", [("tdx-daily-packages",), ("alpha-equity-packages",),
                                  ("tdx-daily-packages", "alpha-equity-packages")])
def test_local_fallback_is_dated_and_shared_with_read_only_preflight(tmp_path, monkeypatch, pools):
    day = "2026-12-29"
    for pool in pools:
        archive.publish(tmp_path / pool / "20261229.zip", b"same")
    calls = []
    monkeypatch.setattr(archive.TdxDailyPackageService, "parse_research_session",
                        lambda raw, when: calls.append((raw, str(when))))
    assert forward_preflight.quote_state(tmp_path, day) == "cached"
    assert not (tmp_path / archive.FOLDER).exists() and not calls
    archive.quotes(tmp_path, [day, day], None)
    assert calls == [(b"same", day)]
    assert forward_preflight.quote_state(tmp_path, day) == "archived"
    with pytest.raises(ValueError, match="仅复用"):
        archive.quotes(tmp_path, ["2026-12-30"], None)


def test_conflicting_fallback_and_invalid_or_linked_cache_cannot_be_published(tmp_path):
    day, name = "2026-12-29", "20261229.zip"
    first = tmp_path / "tdx-daily-packages" / name
    second = tmp_path / "alpha-equity-packages" / name
    archive.publish(first, b"one")
    archive.publish(second, b"two")
    with pytest.raises(ValueError, match="不一致"):
        archive.quotes(tmp_path, [day], None)
    second.write_bytes(b"")
    assert forward_preflight.quote_state(tmp_path, day) == "invalid"
    second.unlink()
    second.symlink_to(first)
    with pytest.raises(ValueError, match="禁止链接"):
        archive.quotes(tmp_path, [day], None)
    assert not (tmp_path / archive.FOLDER).exists()


async def test_valuation_replay_checks_partition_count_and_ignores_unavailable_future(tmp_path):
    (tmp_path / archive.FOLDER).mkdir()
    day = "2021-12-31"
    save(tmp_path / DB_NAME, "valuation", day, [("600519", "测试", 1, 12, 2)], day)
    await archive.valuations(tmp_path, None, [day, "2022-01-04"])
    target = tmp_path / archive.FOLDER / DB_NAME
    assert archive.valuation_rows(target, day) == archive.valuation_rows(tmp_path / DB_NAME, day)
    assert archive.valuation_rows(target, "2022-01-04") is None
    with sqlite3.connect(target) as db:
        db.execute("DELETE FROM valuation")
    with pytest.raises(ValueError, match="分区不完整"):
        archive.valuation_rows(target, day)


def _item(**fields):
    return dict(dict(SECUCODE="600001.SH", REPORT_DATE="2021-12-31", EX_DIVIDEND_DATE="2022-06-01",
                     EQUITY_RECORD_DATE="2022-05-31", ASSIGN_PROGRESS="实施分配", BONUS_IT_RATIO=3,
                     BONUS_RATIO=1, IT_RATIO=2, PRETAX_BONUS_RMB=5, NOTICE_DATE="2022-05-25"), **fields)


class Source:
    def __init__(self, *records):
        self.records = records

    async def get_json(self, provider, url, *, params):
        if not self.records:
            return {"success": False}
        page = params["pageNumber"]
        assert params["sortColumns"].startswith("EX_DIVIDEND_DATE")
        return dict(success=True, result=dict(pages=len(self.records), count=len(self.records),
                                              data=[self.records[page - 1]]))


async def test_ex_dates_have_per_share_terms_and_unverified_records_do_not_disappear(tmp_path):
    first, last = date(2022, 1, 1), date(2022, 12, 31)
    source = Source(_item(), _item(SECUCODE="300001.SZ", NOTICE_DATE="2022-06-03"),
                    _item(SECUCODE="920001.BJ"), _item(SECUCODE="600004.SH", BONUS_IT_RATIO=5))
    await archive.notices(tmp_path, source, last)
    await archive.notices(tmp_path, Source(), last)
    path = archive.action_file(tmp_path, first, last)
    payload = archive.read_notices(path, first, last)
    a, b, c = payload["rows"]
    assert a["verified"] and a["cash"] == .5 and a["shares"] == .3
    assert not b["verified"] and not c["verified"]
    with pytest.raises(ValueError, match="错配"):
        market.actions(tmp_path, last, ["2022-06-02"])
    payload["rows"].pop()
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="校验"):
        archive.read_notices(path, first, last)


@pytest.mark.parametrize("source,exc", [
    (Source(), ProviderError),
    (Source(_item(), _item()), ValueError),
    (Source(_item(EX_DIVIDEND_DATE="2022-07-01")), ValueError),
    (Source(_item(PRETAX_BONUS_RMB=-1)), ValueError),
    (Source(_item(PRETAX_BONUS_RMB="NaN")), ValueError),
])
async def test_rejects_missing_duplicate_wrong_window_or_negative_records(source, exc):
    with pytest.raises(exc):
        await distributions(source, date(2022, 6, 1), date(2022, 6, 30))


def test_replay_refuses_a_gap_in_the_index_even_if_stock_count_is_stable(tmp_path, monkeypatch):
    def decode(raw, day):
        return ["000001"], [], SimpleNamespace(close=10., previous_close=9.), SimpleNamespace(close=1., previous_close=1.)
    monkeypatch.setattr(market, "decode", decode)
    monkeypatch.setattr(archive, "read_package", lambda path: b"package")
    with pytest.raises(ValueError, match="不连续"):
        market.prices(tmp_path, ["2022-01-04", "2022-01-05"])


def test_dense_price_columns_stay_sorted_across_an_exit_new_listing_and_daily_reordering(tmp_path, monkeypatch):
    days = ["2022-01-04", "2022-01-05", "2022-01-06"]
    rows = [(["600001", "000001"], [10, 20]), (["000001", "600001"], [21, 11]),
            (["300001", "000001"], [30, 22])]

    def decode(raw, day):
        codes, closes = rows[days.index(day)]
        quotes = np.zeros(len(codes), dtype=market._BAR)
        quotes["close"] = closes
        ref = SimpleNamespace(close=10., previous_close=10.)
        return codes, quotes, ref, ref

    monkeypatch.setattr(market, "decode", decode)
    monkeypatch.setattr(archive, "read_package", lambda path: path.name.encode())
    codes, bars, _, passive, hashes = market.prices(tmp_path, days)
    assert codes == ("000001", "300001", "600001")
    assert bars["close"].tolist() == [[20., 0., 10.], [21., 0., 11.], [22., 30., 0.]]
    assert list(hashes) == days and len(set(hashes.values())) == len(days)
    assert passive.tolist() == [10., 10., 10.]


@pytest.fixture
def matrix(tmp_path, monkeypatch):
    days = ("2022-01-04", "2022-01-05")
    batches = tmp_path / archive.FOLDER / "batches"
    batches.mkdir(parents=True)
    calls = []
    for day in days:
        (batches / (day.replace("-", "") + ".zip")).write_text(day)

    def decode(raw, day):
        calls.append(day)
        quotes = np.zeros(1, dtype=market._BAR)
        quotes["close"] = 10 + days.index(day)
        ref = SimpleNamespace(close=10., previous_close=10.)
        return ["600001"], quotes, ref, ref

    monkeypatch.setattr(market, "decode", decode)
    price_cache.build(tmp_path, days)
    return days, calls, price_cache.paths(tmp_path, days)[0]


def test_replay_verifies_packages_without_decoding_again_and_isolates_prefix(tmp_path, matrix):
    days, calls, _ = matrix
    codes, bars, index, passive, packages = market.prices(tmp_path, days)
    assert calls == list(days) and codes == ("600001",) and not bars.flags.writeable
    assert bars["close"].ravel().tolist() == [10, 11] and list(packages) == list(days)
    assert index.tolist() == passive.tolist() == [10, 10]
    assert market.prices(tmp_path, days[:1])[1].shape == (1, 1) and calls[-1] == days[0]
    price_cache.build(tmp_path, days, verify=True)
    assert calls == [*days, days[0], *days]


@pytest.mark.parametrize("damage", ["raw", "bars", "truncate", "metadata", "symlink"])
def test_matrix_never_masks_invalid_source_or_corrupted_cache(tmp_path, matrix, damage):
    days, _, path = matrix
    body = path.with_suffix(".bin")
    if damage == "raw":
        (tmp_path / archive.FOLDER / "batches" / "20220104.zip").write_text("changed")
    elif damage == "bars":
        body.write_bytes(b"x" * body.stat().st_size)
    elif damage == "truncate":
        body.write_bytes(b"")
    elif damage == "metadata":
        path.write_text("{}")
    else:
        body.unlink()
        body.symlink_to(path)
    with pytest.raises(ValueError):
        market.prices(tmp_path, days)


def test_shared_proof_is_limited_to_one_read_including_exception_cleanup(tmp_path, monkeypatch):
    path = tmp_path / "income"
    path.write_bytes(b"abc")
    calls = []
    digest = archive.file_digest

    def counted(stream, algorithm):
        calls.append(stream.name)
        return digest(stream, algorithm)

    inputs = quality_archive.quality_inputs
    monkeypatch.setattr(archive, "file_digest", counted)
    monkeypatch.setattr(inputs, "needed", lambda days: [("income", "2023-06-30")])
    monkeypatch.setattr(inputs, "location", lambda *args: path)
    sources = [dict(kind="income", day="2023-06-30", fileDigest=archive.fingerprint(b"abc"))]
    with pytest.raises(ValueError, match="发生变化"), archive.verified_files():
        assert early_archive.fingerprint(path, 1) == sources[0]["fileDigest"]
        quality_archive.check_sources(tmp_path, sources, [])
        with pytest.raises(ValueError, match="大小"):
            archive.file_proof(path, 0)
        assert len(calls) == 1
        replacement = tmp_path / "replacement"
        replacement.write_bytes(b"xyz")
        replacement.replace(path)
        quality_archive.check_sources(tmp_path, sources, [])
    assert len(calls) == 2
    assert archive.file_proof(path, 1) == archive.fingerprint(b"xyz")
    with archive.verified_files():
        assert archive.file_proof(path, 1) == archive.fingerprint(b"xyz")
        path.rename(replacement)
        path.symlink_to(replacement)
        with pytest.raises(ValueError, match="类型"):
            archive.file_proof(path, 1)
    assert len(calls) == 4


def test_replaced_file_during_hash_is_never_cached(tmp_path, monkeypatch):
    path = tmp_path / "income"
    path.write_bytes(b"abc")
    digest = archive.file_digest

    def changed(stream, algorithm):
        result = digest(stream, algorithm)
        other = tmp_path / "replacement"
        other.write_bytes(b"xyz")
        other.replace(path)
        return result

    with archive.verified_files():
        with monkeypatch.context() as patch:
            patch.setattr(archive, "file_digest", changed)
            with pytest.raises(ValueError, match="读取期间"):
                archive.file_proof(path, 1)
        assert archive.file_proof(path, 1) == archive.fingerprint(b"xyz")


def test_early_calendar_copy_and_holiday_key(monkeypatch):
    days = early_protocol.sessions()
    first = days.pop(0)
    assert early_protocol.sessions()[0] == first == "2017-10-09"
    monkeypatch.setitem(early_protocol.CLOSURES, 2017, ((1009, 1009),))
    assert early_protocol.sessions() == days


@pytest.mark.parametrize("field", ["accounts", "accountDays", "fills"])
def test_account_checks_include_all_rules_cases_and_individual_start_lengths(tmp_path, monkeypatch, field):
    monkeypatch.setattr(quality_archive, "proof_bytes", lambda *args: b"book")
    rules = ("a", "b")
    cases = quality_archive.replay.CASES
    item = dict(drawdown=-.1, net=.1, pending=0, fills=3, costRate=0, basisGaps=0)
    accounts = {name: dict.fromkeys(cases, item) for name in rules}
    rows = [dict(days=days, proof="test", accounts=accounts) for days in (5, 7)]
    width = len(rules) * len(cases)
    checks = dict(accounts=2 * width, accountDays=12 * width, fills=6 * width)
    quality_archive.check_books(tmp_path, rows, checks, rules)
    checks[field] -= 1
    with pytest.raises(ValueError, match="核对数量"):
        quality_archive.check_books(tmp_path, rows, checks, rules)
