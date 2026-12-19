import json
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.models import DataCapability, DataEnvelope, StockSymbol
from finscope_market_data.paper import action_history
from finscope_market_data.paper import cross_decay_recheck as recheck
from finscope_market_data.providers.baostock_actions import BaostockActionProvider

STOCK = StockSymbol(code="300735", market="SZ")
EX = "2026-11-03"
SCOPE = ("2026-11-02", "2026-11-05")
CHECK = datetime.fromisoformat("2026-11-03T18:00:00+08:00")
CASH = {"ex_date": EX, "pay_date": EX, "dividend_per_share": 0.085, "per_share_bonus": 0}


def history(**changes):
    payload = {
        "symbol": STOCK,
        "capability": DataCapability.CORPORATE_ACTIONS,
        "source_code": action_history.SOURCE,
        "quality_status": "FRESH_PRIMARY",
        "retrieved_at": CHECK,
        "data": {"symbol": STOCK, "items": [{**CASH, "ex_date": "2026-10-15"}]},
    }
    return DataEnvelope(**(payload | changes))


def review(root, item, rights=()):
    store = SimpleNamespace(load_scoped=lambda *args: item)
    tape = recheck.ReviewTape(root, [SCOPE[0], EX], SCOPE, store, CHECK)
    tape.rights[STOCK.code] = tape.load(STOCK.code)[1] + list(rights)
    return tape


@pytest.mark.parametrize(
    "change",
    [
        {"retrieved_at": CHECK + timedelta(seconds=1)},
        {"retrieved_at": CHECK.replace(hour=14, minute=59)},
        {"retrieved_at": CHECK.replace(tzinfo=None)},
        {"retrieved_at": CHECK - timedelta(days=1)},
        {"source_code": "UNVERIFIED"},
        {"quality_status": "STALE_FALLBACK"},
        {"capability": DataCapability.QUOTE},
        {"symbol": StockSymbol(code="300736", market="SZ")},
        {"data": {"symbol": {"code": "300736", "market": "SZ"}, "items": [CASH]}},
        {"data": {"symbol": STOCK, "items": []}},
    ],
)
def test_invalid_snapshot_never_proves_an_empty_ex_date(tmp_path, change):
    tape = review(tmp_path, history(**change))
    with pytest.raises(ValueError, match="有效的权益记录"):
        tape.actions(STOCK.code, EX)
    assert not tape.full_days


def test_no_lookahead_across_days_and_stop_at_close(tmp_path):
    tape = review(tmp_path, history(retrieved_at=CHECK.replace(hour=15)))
    assert tape.actions(STOCK.code, EX) == []
    with pytest.raises(ValueError, match="缺少"):
        tape.actions(STOCK.code, SCOPE[1])
    assert tape.full_days == {(EX, STOCK.code)}
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("start", [SCOPE[0], "2026-10-30"])
def test_an_archived_event_without_terms_blocks_a_newer_empty_result(tmp_path, start):
    folder = tmp_path / "strategy-trials" / "actions"
    folder.mkdir(parents=True)
    row = {
        "source": BaostockActionProvider.source,
        "instrumentCode": "300735.SZ",
        "status": "COVERED",
        "fromDate": start,
        "throughDate": SCOPE[1],
        "exDates": [EX],
    }
    (folder / f"300735-{start}-{SCOPE[1]}.json").write_text(json.dumps(row))
    tape = review(tmp_path, history(), [(*SCOPE, [], set())])
    with pytest.raises(ValueError, match="300735 存在除权记录"):
        tape.actions(STOCK.code, EX)
    assert not tape.full_days


def test_confirmed_cash_remains_income_and_inconsistent_terms_block(tmp_path):
    record = (*SCOPE, [CASH], set())
    current = history(data={"symbol": STOCK, "items": [CASH]})
    tape = review(tmp_path, current, [record])
    assert tape.actions(STOCK.code, EX) == [CASH]
    assert not tape.full_days
    for conflict in (
        (*SCOPE, [], set()),
        (*SCOPE, [{**CASH, "pay_date": SCOPE[1]}], set()),
        (*SCOPE, [{**CASH, "dividend_per_share": 0.045}], set()),
    ):
        with pytest.raises(ValueError, match="冲突"):
            review(tmp_path, current, [record, conflict]).actions(STOCK.code, EX)
    with pytest.raises(ValueError, match="完整历史冲突"):
        review(tmp_path, history(), [record]).actions(STOCK.code, EX)


def test_daily_closes_are_local_and_reloaded_on_file_replacement(tmp_path, monkeypatch):
    reads = []

    def parse(content, day):
        assert str(day) == EX
        reads.append(content)
        return {"SH": {}, "SZ": {STOCK.code: float(content)}, "BJ": {"920002": 16.20}}

    prices = recheck.DailyPrices(tmp_path)
    monkeypatch.setattr(recheck.TdxDailyPackageService, "parse_traded_closes", parse)
    assert prices.get(EX, {}) == {}
    prices.directory.mkdir()
    path = prices.directory / "20261103.zip"
    path.write_bytes(b"18.76")
    assert prices.get(EX, {}) == prices.get(EX, {}) == {STOCK.code: 18.76}
    other = path.with_suffix(".new")
    other.write_bytes(b"18.77")
    other.replace(path)
    assert prices.get(EX, {}) == {STOCK.code: 18.77}
    assert reads == [b"18.76", b"18.77"]


@pytest.mark.parametrize(
    "scope,changes",
    [
        (SCOPE[0] + "|None", {}),
        ("None|None", {}),
        ("|", {}),
        (EX + "|" + EX, {"source_code": "UNVERIFIED"}),
        (EX + "|" + EX, {"retrieved_at": CHECK + timedelta(seconds=1)}),
        (EX + "|" + EX, {"symbol": StockSymbol(code="600000", market="SH")}),
        (EX + "|" + EX, {"quality_status": "STALE_FALLBACK"}),
        (EX + "|" + EX, {"retrieved_at": CHECK.replace(hour=14, minute=59)}),
    ],
)
def test_scoped_history_cannot_use_open_bounds_future_data_or_a_different_stock(tmp_path, scope, changes):
    tape = review(tmp_path, None)
    assert tape.snapshot_actions(STOCK.code, scope, history(**changes).model_dump(mode="json")) is None


def test_morning_snapshot_keeps_prior_days_but_not_a_negative_for_today(tmp_path):
    tape = review(tmp_path, None)
    series = history(retrieved_at=CHECK.replace(hour=14, minute=59))
    scope = SCOPE[0] + "|" + EX
    previous = tape.snapshot_actions(STOCK.code, scope, series.model_dump(mode="json"))
    assert previous == (SCOPE[0], SCOPE[0], [], set())
    tape.rights[STOCK.code] = [previous]
    assert tape.actions(STOCK.code, SCOPE[0]) == []
    with pytest.raises(ValueError, match="有效的权益记录"):
        tape.actions(STOCK.code, EX)
    # An explicit ex-date is still a contradiction if another source reports an empty day.
    series = history(retrieved_at=CHECK.replace(hour=12), data={"symbol": STOCK, "items": [CASH]})
    tape.snapshot_actions(STOCK.code, scope, series.model_dump(mode="json"))
    tape.rights[STOCK.code].append((*SCOPE, [], set()))
    with pytest.raises(ValueError, match="存在除权记录"):
        tape.actions(STOCK.code, EX)


def test_overnight_coverage_checks_source_symbol_and_local_reception_before_using_it(tmp_path):
    stamp = "2026-11-03T16:00:00"
    record = {
        "source": BaostockActionProvider.source,
        "receivedAt": stamp,
        "instrumentCode": "300735.SZ",
        "fromDate": SCOPE[0],
        "throughDate": SCOPE[0],
        "status": "COVERED",
        "exDates": [],
    }

    def archived(details):
        with sqlite3.connect(tmp_path / "overnight-research.db") as db:
            db.execute("CREATE TABLE IF NOT EXISTS overnight_action_verification(code,received_at,payload)")
            db.execute("DELETE FROM overnight_action_verification")
            db.execute(
                "INSERT INTO overnight_action_verification VALUES(?,?,?)",
                ("300735.SZ", details["receivedAt"], json.dumps(details)),
            )
        return review(tmp_path, None)

    assert archived(record).actions(STOCK.code, SCOPE[0]) == []
    for changes in (
        {"source": "UNKNOWN"},
        {"instrumentCode": "300736.SZ"},
        {"throughDate": EX},
        {"receivedAt": "2026-11-03T18:00:01"},
        {"receivedAt": "2026-11-02T12:00:00"},
    ):
        with pytest.raises(ValueError, match="有效的权益记录"):
            archived(record | changes).actions(STOCK.code, SCOPE[0])


def test_full_history_uses_unbounded_router_scope_and_never_erases_a_conflicting_ex_date(tmp_path):
    items = {"|": history()}
    store = SimpleNamespace(load_scoped=lambda kind, symbol, scope: items.get(scope))
    tape = review(tmp_path, None)
    tape.store = store
    assert tape.actions(STOCK.code, EX) == []
    assert (EX, STOCK.code) in tape.full_days
    items["None|None"] = history(data={"symbol": STOCK, "items": [CASH]})
    conflicting = review(tmp_path, None)
    conflicting.store = store
    with pytest.raises(ValueError, match="除权记录"):
        conflicting.actions(STOCK.code, EX)
