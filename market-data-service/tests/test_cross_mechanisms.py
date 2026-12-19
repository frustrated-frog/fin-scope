from datetime import datetime
from math import prod

import pytest

from finscope_market_data.paper import cross_flows, cross_mechanisms
from finscope_market_data.paper.alpha_daily import get, save
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_mechanism_study import validation_blocks
from finscope_market_data.paper.cross_trial_tape import TrialDailyTape
from finscope_market_data.providers.baostock_actions import BaostockActionProvider

DAYS = ["2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14"]
DAY = DAYS[-1]
CODE = "600001"


def ranked(strategy, rows, control=False):
    ctx = dict(rows=rows, equity=10000, rawCloses=dict.fromkeys(rows, 10.), positionDetails={}, control=control)
    return RankedTargets.model_validate(strategy(ctx)).ranked


def test_inflow_tests_persistence_at_equal_price_limits():
    row = dict(prior_flows=[1., 2., 3.], momentum_5=.02, return_1=0., avg_amount_20=500.)
    rows = {"A": row, "B": dict(row, prior_flows=[-1., 2., 6.]), "C": dict(row, prior_flows=None),
            "D": dict(row, momentum_5=.08), "E": dict(row, prior_flows=[1., 2., -5.])}
    assert ranked(cross_mechanisms._inflow, rows) == ["A"]
    assert ranked(cross_mechanisms._inflow, rows, True) == ["B", "A"]


def test_rotation_needs_breadth_expansion_and_different_sectors():
    def group(name, count, ratio, up):
        return {name + str(i): dict(industry=name, momentum_5=.06 if i < up else -.01,
                                    relative_momentum_20=.05, amount_ratio_20=ratio, volatility_20=.02)
                for i in range(count)}
    rows = group("A", 6, 1.1, 4) | group("B", 5, 1.3, 5) | group("C", 6, .9, 5) | group("D", 6, 1.2, 3)
    assert ranked(cross_mechanisms._rotation, rows) == ["A0"]
    assert ranked(cross_mechanisms._rotation, rows, True) == ["A0", "C0"]


def test_reversal_separates_shock_from_confirmation_and_excludes_adverse_filings():
    valid = dict(filing_age=20, earnings_yoy=.1, revenue=.02, roe=.1, momentum_5=-.046, return_1=.02,
                 amount_ratio_20=.98, volatility_20=.02)
    rows = {"A": valid, "B": dict(valid, momentum_5=-.09, return_1=-.01),
            "C": dict(valid, earnings_yoy=-.02), "D": dict(valid, revenue=-.04), "E": dict(valid, filing_age=3),
            "F": dict(valid, filing_age=151), "G": dict(valid, roe=None)}
    assert ranked(cross_mechanisms._reversal, rows) == ["A"]
    assert ranked(cross_mechanisms._reversal, rows, True) == ["B", "A"]


def test_lagged_flow_requires_consecutive_dated_records_and_separate_prospective_vintage(tmp_path):
    original = {"return_1": .01}
    frames = {DAY: {CODE: original}}
    captured = datetime.fromisoformat(DAY + "T18:30:00+08:00")
    record = dict(code=CODE, source=cross_flows.SinaCapitalFlowProvider.provider_code, through=DAY,
                  values=dict(zip(DAYS, [1., 2., 3., 999.])), retrievedAt=captured.isoformat())

    def write(folder, data):
        path = tmp_path / "strategy-trials" / folder / DAY / f"{CODE}.json"
        path.parent.mkdir(exist_ok=True, parents=True)
        save(path, data)

    def join(days=DAYS, cutoff=None):
        return cross_flows.usable(cross_flows.attach_prior(tmp_path, frames, days, DAY, live_cutoff=cutoff)[DAY])

    write("daily-flow", record)
    assert join()
    assert cross_flows.attach_prior(tmp_path, frames, DAYS, DAY, recorded_before=captured)[DAY]["complete"] == 1
    earlier = captured.replace(hour=17)
    assert cross_flows.attach_prior(tmp_path, frames, DAYS, DAY, recorded_before=earlier)[DAY]["complete"] == 0
    assert frames[DAY][CODE]["prior_flows"] is None
    for invalid in ("", DAY + "T15:00:00"):
        write("daily-flow", {**record, "retrievedAt": invalid})
        assert cross_flows.attach_prior(tmp_path, frames, DAYS, DAY, recorded_before=captured)[DAY]["complete"] == 0
    write("daily-flow", record)
    assert join()
    assert frames[DAY][CODE]["prior_flows"] == [1., 2., 3.]
    assert "prior_flows" not in original
    assert not join(["2026-12-08", *DAYS[1:]])
    assert not join(cutoff=captured)
    write("prospective-flow", record)
    assert not join(cutoff=captured.replace(hour=18, minute=0))
    assert join(cutoff=captured)
    write("prospective-flow", dict(record, code="000002"))
    assert not join(cutoff=captured)
    assert frames[DAY][CODE]["prior_flows"] is None
    assert not cross_flows.usable(dict(screened=0, complete=0))
    assert not cross_flows.usable(dict(screened=10, complete=8))


def test_validation_partitions_the_same_ledger_without_omitting_boundary_returns():
    levels = [1., 1.1, 1.2, 1.05]
    sample = dict(curve=[[d, v, 2 - v] for d, v in zip(DAYS, levels)], indexCurve=dict(zip(DAYS, levels)))
    blocks = validation_blocks(sample, 2)
    assert [b["days"] for b in blocks] == [2, 2]
    assert blocks[1]["start"] == DAYS[2]
    assert blocks[1]["net"] == pytest.approx(1.05 / 1.1 - 1)
    assert prod(1 + b["control"] for b in blocks) == pytest.approx(.95)


def test_supplement_incomplete_cash_record_without_inventing_amount(tmp_path, monkeypatch):
    path = tmp_path / "strategy-trials" / "actions" / f"{CODE}-{DAYS[0]}-{DAY}.json"
    path.parent.mkdir(parents=True)
    record = dict(instrumentCode=CODE + ".SH", fromDate=DAYS[0], throughDate=DAY, exDates=[DAY], status="COVERED")
    save(path, record)
    detail = dict(ex_date=DAY, pay_date=DAY, dividend_per_share=.12, per_share_bonus=0.)
    monkeypatch.setattr(BaostockActionProvider, "fetch", lambda *a: dict(record, dividends=[detail]))
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, False)
    assert tape.actions(CODE, DAY) is None
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, True)
    assert tape.actions(CODE, DAY) == [detail]
    assert get(path)["dividends"] == [detail]


def test_independent_windows_use_prior_close_and_reject_unresolved_day(monkeypatch):
    import json
    import sqlite3
    from finscope_market_data.paper import cross_trial_report

    dates = ["2026-12-" + str(d).zfill(2) for d in (1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18, 21)]
    versions = [dict(id=i, started="2026-11-30T18:00:00+08:00", control=bool(i), capital=10000) for i in range(2)]
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE paper_point(id INTEGER, at TEXT, point TEXT)")
    for i, day in enumerate(dates, 1):
        for leg in range(2):
            point = json.dumps(dict(equity=10000 + (0 if leg else 100 * i), stale=[], unresolvedActions=[]))
            db.execute("INSERT INTO paper_point VALUES (?,?,?)", (leg, day + "T15:00:00+08:00", point))
    monkeypatch.setattr(cross_trial_report.performance_ledger, "benchmark_levels",
                        lambda store, days, base: dict.fromkeys(days, base))
    check = cross_trial_report.prospective_validation(db, versions, None)
    assert len(check["windows"]) == 2 and not check["reason"]
    assert check["windows"][1]["net"] == pytest.approx(1.15 / 1.05 - 1)
    db.execute("UPDATE paper_point SET point=json_set(point,'$.unresolvedActions',json('[1]')) WHERE at LIKE '2026-12-10%'")
    check = cross_trial_report.prospective_validation(db, versions, None)
    assert not check["windows"] and "跳过" in check["reason"]
    db.close()


def test_confirmed_halt_is_only_a_mark_never_an_opening(tmp_path, monkeypatch):
    from finscope_market_data.paper.cross_trial_tape import VerifiedOpeningTape
    from finscope_market_data.paper.engine import new_book, settle_fill
    from finscope_market_data.providers.baostock_suspensions import BaostockSuspensionProvider, FIELDS
    status = dict(fields=list(FIELDS), rows=[[DAY, "sh.600001", "10", "10", "10", "10", "", "", "3", "0"]])
    monkeypatch.setattr(BaostockSuspensionProvider, "fetch", lambda *_: status)
    tape = VerifiedOpeningTape(TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, False), DAYS, fill=True)
    monkeypatch.setattr(tape.minutes, "warm", lambda *a: None)
    assert tape.openings(DAY, {CODE}) == {}
    assert tape.closes(DAY, {CODE})[CODE].close == 10
    book = new_book(10000.)
    settle_fill(book, CODE, "BUY", DAYS[0], 100, 1000., 0.)
    book["positions"][CODE]["price"] = 10.
    opening = datetime.fromisoformat(DAY + "T09:35:00+08:00")
    events, _ = tape.match(book, {}, {}, opening, None)
    assert not tape.gaps and events[0]["action"] == "未成交"
    assert "停牌" in events[0]["reason"]
    assert CODE in book["positions"]
    monkeypatch.setattr(tape.minutes, "openings", lambda *_: {CODE: object()})
    with pytest.raises(ValueError, match="冲突"):
        tape.openings(DAY, {CODE})


@pytest.mark.parametrize("index,value", [(0, DAYS[0]), (1, "sz.600001"), (3, "11"), (6, "10"), (7, "NaN"),
                                         (8, "2"), (9, "1")])
def test_missing_quote_cannot_be_classed_as_halt_without_consistent_proof(index, value):
    from finscope_market_data.providers.baostock_suspensions import BaostockSuspensionProvider, FIELDS
    row = [DAY, "sh.600001", "10", "10", "10", "10", "", "", "3", "0"]
    row[index] = value
    payload = dict(fields=list(FIELDS), rows=[row])
    assert BaostockSuspensionProvider.confirmed_close(payload, CODE + ".SH", DAY) is None


def test_overlap_confirms_only_covered_empty_dates_and_preserves_ex_dates(tmp_path, monkeypatch):
    directory = tmp_path / "strategy-trials" / "actions"
    directory.mkdir(parents=True)
    record = {
        "instrumentCode": CODE + ".SH", "fromDate": DAYS[1], "throughDate": DAY,
        "exDates": [DAYS[2]], "status": "COVERED", "source": BaostockActionProvider.source,
    }
    path = directory / f"{CODE}-{DAYS[1]}-{DAY}.json"
    save(path, record)
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, False)
    assert tape.actions(CODE, DAYS[1]) == []
    assert tape.actions(CODE, DAYS[0]) is None
    assert tape.actions(CODE, DAYS[2]) is None
    assert list(tape.empty_evidence) == [f"{DAYS[1]}/{CODE}"]
    tape.rights[CODE] = [(DAYS[0], DAY, None, {DAY})]
    assert tape.actions(CODE, DAY) is None
    for field, value in (("source", "UNKNOWN"), ("instrumentCode", "600000.SH"), ("status", "INCOMPLETE"),
                         ("throughDate", DAYS[2]), ("exDates", [DAYS[0]])):
        save(path, {**record, field: value})
        tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, False)
        assert tape.actions(CODE, DAYS[1]) is None
    save(path, record)
    save(directory / f"{CODE}-{DAYS[0]}-{DAY}.json", {**record, "fromDate": DAYS[0], "exDates": [DAYS[1]]})
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, False)
    assert tape.actions(CODE, DAYS[1]) is None


def test_partial_dividend_refresh_keeps_prior_evidence_but_rejects_conflicting_cash(tmp_path, monkeypatch):
    path = tmp_path / "strategy-trials" / "actions" / f"{CODE}-{DAYS[0]}-{DAY}.json"
    path.parent.mkdir(parents=True)
    detail = dict(ex_date=DAY, pay_date=DAY, dividend_per_share=.12, per_share_bonus=0.)
    record = dict(instrumentCode=CODE + ".SH", fromDate=DAYS[0], throughDate=DAY, exDates=[DAYS[1], DAY],
                  status="COVERED", dividends=[detail])
    save(path, record)
    monkeypatch.setattr(BaostockActionProvider, "fetch", lambda *a: dict(record, dividends=[]))
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, True)
    assert tape.actions(CODE, DAYS[0]) == []
    assert tape.actions(CODE, DAY) == [detail]
    assert tape.actions(CODE, DAYS[1]) is None
    other = dict(record, dividends=[dict(detail, dividend_per_share=.05)])
    monkeypatch.setattr(BaostockActionProvider, "fetch", lambda *a: other)
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAY, True)
    assert tape.actions(CODE, DAY) is None
    assert tape.action_errors[CODE] == "CONFLICTING_ACTIONS"
