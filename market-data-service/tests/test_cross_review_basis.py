"""Only post-trade price observations may be rebased, with exact reproduction on both phases."""
from copy import deepcopy
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from finscope_market_data.models import StockSymbol
from finscope_market_data.paper import cross_review_basis as basis
from finscope_market_data.paper import cross_revision, cross_trade_path

DAYS = ["2026-03-23", "2026-03-24", "2026-03-25", "2026-03-26", "2026-03-27",
        "2026-03-30", "2026-03-31", "2026-04-01", "2026-04-02"]
CODE = "600001"
SERIES = [["2025-04-30", 1.05321021], ["2026-07-30", 1.0150123], ["2026-12-21", 1.]]
REQUEST = {"mechanismRevision": {"digest": "1" * 64}}


def raw(day):
    i = DAYS.index(day)
    return SimpleNamespace(symbol=StockSymbol(market="SH", code=CODE), business_date=date.fromisoformat(day),
                           volume=12000, open=7.63 + .07 * i, close=7.62 + .11 * i)


def adjusted(anchor):
    factor = SERIES[0][1] / anchor
    return SimpleNamespace(opening=lambda d, _: round(raw(d).open / factor, 6),
                           close=lambda d, _: round(raw(d).close / factor, 6))


def report(panel):
    trades = [dict(code=CODE, start=DAYS[1], end=DAYS[3], fees=5., net=3.)]
    return dict(trades=trades, switches=cross_trade_path.observations(trades, DAYS, panel, {}), closed=1)


@pytest.fixture
def trial(monkeypatch):
    class ReplayClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat("2026-12-28T12:00:00+08:00").astimezone(tz)

    monkeypatch.setattr(basis, "datetime", ReplayClock)
    current = adjusted(1.)
    original = report(adjusted(SERIES[1][1]))
    revised = report(current)
    assert revised != original
    sample = dict(strategy=dict(missingRaw=0, staleMarks=0, unresolvedActionDays=0), orders=[{"filled": 100}],
                  curve=[[d, 1., 1.] for d in DAYS], indexCurve={d: 1. for d in DAYS},
                  tradeReview=original, unresolved=[], openingGaps={}, actionErrors={})
    child = dict(deepcopy(sample), control=deepcopy(sample["strategy"]), controlOrders=deepcopy(sample["orders"]),
                 controlReview=deepcopy(revised), tradeReview=revised)
    sessions = dict(sessions={day: dict(ready=[CODE], candidates=[CODE], weights={CODE: .1}, control={CODE: .1})
                              for day in DAYS})
    parent = dict(_recordedAt="2026-12-14T18:42:06+08:00", validation=dict(mechanism="inflow"),
                  selection=sessions, execution={p: deepcopy(sample) for p in cross_revision.PHASES})
    row = dict(validation=dict(mechanism="inflow"), selection=deepcopy(sessions),
               execution={p: deepcopy(child) for p in cross_revision.PHASES})
    monkeypatch.setattr(basis, "_capture", AsyncMock(return_value={CODE: deepcopy(SERIES)}))
    monkeypatch.setattr(basis.TdxDailyPackageService, "read_cached", lambda self, d: [raw(d.isoformat())])
    return current, parent, row


@pytest.mark.parametrize("amount", [0.42, 0.41, None])
def test_cash_adjustment_needs_independent_evidence_and_exact_original_review(tmp_path, trial, monkeypatch, amount):
    _, parent, row = trial
    parent["validation"]["mechanism"] = row["validation"]["mechanism"] = "reversal"
    series = deepcopy(SERIES[:2])
    series[-1][1] = 1.
    monkeypatch.setattr(basis, "_capture", AsyncMock(return_value={CODE: series}))
    cash = SimpleNamespace(opening=lambda d, _: raw(d).open - .42, close=lambda d, _: raw(d).close - .42)
    for phase in cross_revision.PHASES:
        parent["execution"][phase]["tradeReview"] = report(adjusted(1.))
        row["execution"][phase].update(tradeReview=report(cash), controlReview=report(cash))
    ex = series[-1][0]
    records = [dict(fromDate=DAYS[0], throughDate=ex, exDates=[ex], dividends=[dict(
        ex_date=ex, source="BAOSTOCK_DIVIDEND_BEFORE_TAX", per_share_bonus=0, dividend_per_share=amount
    )])] if amount else []
    monkeypatch.setattr(basis, "verified_action_windows", lambda *args, **kw: records)
    if amount != .42:
        with pytest.raises(ValueError, match="复权系数"):
            basis.reconcile(tmp_path, cash, parent, row, REQUEST, basis.CAPTURE)
        assert "reviewBasis" not in row["validation"]
        return
    basis.reconcile(tmp_path, cash, parent, row, REQUEST, basis.CAPTURE)
    basis.verify_evidence(tmp_path, cash, parent, row, REQUEST)
    cross_revision.verify_comparison(parent, row)
    assert all(v["verifiedCash"] == {ex: .42} for v in row["validation"]["reviewBasis"]["prices"].values())


@pytest.mark.parametrize("mechanism", ["inflow", "reversal"])
def test_both_accounts_use_independent_raw_prices_and_exact_archive_check(tmp_path, trial, monkeypatch, mechanism):
    panel, parent, row = trial
    parent["validation"]["mechanism"] = row["validation"]["mechanism"] = mechanism
    unchanged, fresh = deepcopy(parent), deepcopy(row)
    with pytest.raises(ValueError, match="交易归因"):
        cross_revision.verify_comparison(parent, row)
    basis.reconcile(tmp_path, panel, parent, row, REQUEST, basis.CAPTURE)
    basis._capture.assert_awaited_once_with([CODE])
    evidence = row["validation"]["reviewBasis"]
    assert evidence["anchor"] == "2026-12-14" and evidence["codes"] == [CODE]
    assert evidence["prices"][DAYS[1] + "/" + CODE]["anchorFactor"] == SERIES[1][1]
    assert len(evidence["changes"]) == 4
    for phase in cross_revision.PHASES:
        actual = row["execution"][phase]
        for field in ("tradeReview", "controlReview"):
            assert actual[field] == parent["execution"][phase]["tradeReview"]
        assert all(actual[k] == v for k, v in fresh["execution"][phase].items() if not k.endswith("Review"))
    assert parent == unchanged
    cross_revision.verify_comparison(parent, row)
    monkeypatch.setattr(basis, "_capture", AsyncMock(side_effect=AssertionError("unexpected network request")))
    basis.reconcile(tmp_path, panel, parent, fresh, REQUEST, evidence["digest"])
    assert fresh == row
    basis.verify_evidence(tmp_path, panel, parent, row, REQUEST)
    assert fresh == row
    for changes in evidence["changes"].values():
        assert changes == sorted(changes, key=lambda d: (d["section"], d["index"], d["field"]))


def test_registration_reads_only_traded_symbols_in_both_arms_and_samples(trial):
    _, _, row = trial
    request = dict(REQUEST, researchStart=DAYS[0], researchDate=DAYS[-1])
    row["execution"]["development"]["controlReview"]["trades"].append({"code": "300101"})
    row["execution"]["holdout"]["tradeReview"]["trades"].append({"code": "000021"})
    row["execution"]["holdout"]["controlReview"]["trades"].append({"code": "688002"})
    store = Mock()
    store.research_prices.return_value = {
        "SH:" + CODE: {DAYS[0]: (7.2, 7.3, "QFQ", 121, 888), DAYS[1]: (7., 8., "NONE", 11, 77),
                       DAYS[2]: (7., 7., "QFQ", 0, 0)},
    }
    panel = basis.review_quotes(store, row, request)
    store.research_prices.assert_called_once_with(
        {"SH:" + CODE, "SZ:300101", "SZ:000021", "SH:688002"}, DAYS[0], DAYS[-1])
    assert (panel.opening(DAYS[0], CODE), panel.close(DAYS[0], CODE)) == (7.2, 7.3)
    for day in DAYS[1:]:
        assert panel.opening(day, CODE) is None and panel.close(day, CODE) is None
    row["execution"]["holdout"]["controlReview"]["trades"].append({"code": "688002.SZ"})
    with pytest.raises(ValueError, match="无效证券"):
        basis.review_quotes(store, row, request)
    assert store.research_prices.call_count == 1


def test_registration_detects_quote_change_outside_the_rebased_symbol(tmp_path, trial):
    panel, parent, row = trial
    basis.reconcile(tmp_path, panel, parent, row, REQUEST, basis.CAPTURE)
    request = dict(REQUEST, researchStart=DAYS[0], researchDate=DAYS[-1])
    store = Mock()
    store.research_prices.return_value = {
        "SH:" + CODE: {day: (panel.opening(day, CODE), panel.close(day, CODE), "QFQ", 1000, 7500) for day in DAYS},
    }
    # This candidate-only trade also needs reconstruction, despite not occurring in the receipt.
    other = dict(code="300001", start=DAYS[2], end=DAYS[5], fees=5., net=1.)
    obs = row["execution"]["holdout"]["tradeReview"]
    assert not cross_trade_path.observations([other], DAYS, panel, {})
    obs["trades"].append(other)
    with pytest.raises(ValueError, match="事后观察"):
        basis.verify_evidence(tmp_path, basis.review_quotes(store, row, request), parent, row, request)
    store.research_prices.return_value["SZ:300001"] = store.research_prices.return_value["SH:" + CODE]
    basis.verify_evidence(tmp_path, basis.review_quotes(store, row, request), parent, row, request)


@pytest.mark.parametrize("tamper", ["price", "change", "observation", "removed"])
def test_registration_rechecks_every_rebased_observation_and_receipt(tmp_path, trial, tamper):
    panel, parent, row = trial
    basis.reconcile(tmp_path, panel, parent, row, REQUEST, basis.CAPTURE)
    evidence = row["validation"]["reviewBasis"]
    if tamper == "price":
        evidence["prices"][DAYS[1] + "/" + CODE]["raw"][0] += .01
    elif tamper == "change":
        evidence["changes"].clear()
    elif tamper == "observation":
        row["execution"]["holdout"]["tradeReview"]["trades"][0]["entryChange"][1] += 1e-8
    else:
        (tmp_path / "strategy-trials" / "review-basis" / (evidence["digest"] + ".json")).unlink()
    before = deepcopy(row)
    with pytest.raises(ValueError, match="复权证据"):
        basis.verify_evidence(tmp_path, panel, parent, row, REQUEST)
    assert row == before


@pytest.mark.parametrize("issue", ["order", "weight", "gap", "snapshot", "fee", "one_tick", "not_adjusted", "missing"])
def test_no_partial_application_or_tolerance_for_unexplained_changes(tmp_path, trial, monkeypatch, issue):
    panel, parent, row = trial
    sample = row["execution"]["holdout"]
    if issue == "order":
        sample["controlOrders"][0]["filled"] = 200
    elif issue == "weight":
        row["selection"]["sessions"][DAYS[1]]["control"][CODE] = .2
    elif issue == "gap":
        sample["openingGaps"] = {CODE: [DAYS[1]]}
    elif issue == "snapshot":
        parent["validation"]["flowSnapshot"] = {"format": "FLOW_FRAMES_V1"}
    elif issue == "fee":
        sample["controlReview"]["trades"][0]["fees"] = 5.00000001
    elif issue == "one_tick":
        parent["execution"]["holdout"]["tradeReview"]["trades"][0]["entryChange"][1] += 1e-8
    elif issue == "missing":
        monkeypatch.setattr(basis.TdxDailyPackageService, "read_cached", lambda self, d: [])
    else:
        def changed(self, d):
            bar = raw(d.isoformat())
            bar.open += .01
            return [bar]

        monkeypatch.setattr(basis.TdxDailyPackageService, "read_cached", changed)
    before = deepcopy(row)
    with pytest.raises(ValueError):
        basis.reconcile(tmp_path, panel, parent, row, REQUEST, basis.CAPTURE)
    assert row == before


def test_basis_bound_to_parent_and_integrity_checked_without_fetching(tmp_path, trial, monkeypatch):
    panel, parent, row = trial
    fresh = deepcopy(row)
    basis.reconcile(tmp_path, panel, parent, row, REQUEST, basis.CAPTURE)
    ref = row["validation"]["reviewBasis"]["digest"]
    capture = AsyncMock()
    monkeypatch.setattr(basis, "_capture", capture)
    with pytest.raises(ValueError, match="摘要"):
        basis.reconcile(tmp_path, panel, parent, fresh, REQUEST, "capture")
    with pytest.raises(ValueError, match="原研究"):
        basis.reconcile(tmp_path, panel, parent, fresh, {"mechanismRevision": {"digest": "2" * 64}}, ref)
    (tmp_path / "strategy-trials" / "review-basis" / (ref + ".json")).write_text("{}")
    with pytest.raises(ValueError, match="内容变化"):
        basis.reconcile(tmp_path, panel, parent, fresh, REQUEST, ref)
    capture.assert_not_called()


@pytest.mark.parametrize("series", [[], [["2025-01-01", 0]], [["2025-01-01", -1]], [["2099-01-01", 1]],
                                   [["2025-04-30", 1.01], ["2025-04-30", 1.]], [["2026-07-30", 1.]]])
def test_missing_invalid_or_ambiguous_factor_never_implies_one(tmp_path, trial, monkeypatch, series):
    panel, parent, row = trial
    monkeypatch.setattr(basis, "_capture", AsyncMock(return_value={CODE: series}))
    with pytest.raises(ValueError, match="复权系数"):
        basis.reconcile(tmp_path, panel, parent, row, REQUEST, basis.CAPTURE)
