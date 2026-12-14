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
