from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_live, cross_trial
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_timing import Regime
from finscope_market_data.paper.cross_trial_rules import Intervention, Trial
from finscope_market_data.paper.cross_trial_tape import OpeningTape
from finscope_market_data.paper.engine import SHANGHAI, new_book, settle_fill

DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
A, B = "600001", "600002"


def variant(rule):
    market = {day: SimpleNamespace(regime=Regime.STRONG, index5=.03) for day in DAYS}
    panel = SimpleNamespace(days=DAYS, close=lambda d, c: [10.6, 10.3, 10., 10.][DAYS.index(d)])
    plan = RankedTargets(ranked=[B, A], exposure=.95, slots=1)
    runner = SimpleNamespace(decide_cross_section=lambda *a, **kw: plan)
    return Intervention(rule, runner, panel, market)


def holding():
    book = new_book(10000.)
    settle_fill(book, A, "BUY", DAYS[0], 100, 1000., 0.)
    book["positions"][A]["price"] = 10.6
    return book


def rank(v, day, book, **fields):
    at = datetime.fromisoformat(day).replace(tzinfo=SHANGHAI)
    v.settle(book)
    return v.decide_cross_section({A: fields, B: {}}, day, capital=10000, control=False,
                                  portfolio=cross_live.portfolio_state(book, at)).ranked


def test_interventions_use_only_own_fills_and_reset_after_sale():
    v = variant(Trial.GIVEBACK)
    book = holding()
    assert rank(v, DAYS[0], book) == [B, A]
    book["positions"][A]["price"] = 10.3
    assert rank(v, DAYS[1], book, momentum_5=.01) == [B, A]
    assert rank(v, DAYS[2], book) == [B]
    book["stale"] = [A]
    assert rank(v, DAYS[3], book) == [B, A]
    v.settle(new_book(10000))
    assert not v.history


def test_first_loss_requires_two_weak_closes_and_stops_after_five():
    v, book = variant(Trial.CUT), holding()
    book["positions"][A]["price"] = 9.8
    assert rank(v, DAYS[0], book, return_1=-.02) == [B, A]
    book["positions"][A]["price"] = 9.6
    assert rank(v, DAYS[1], book, return_1=-.02) == [B]
    v.history[A] = [-.01] * 5
    assert rank(v, DAYS[2], book, return_1=-.02) == [B, A]


def test_entry_and_budget_rules_do_not_resize_existing_positions():
    v = variant(Trial.COOL)
    assert rank(v, DAYS[0], new_book(10000), return_1=.05) == [B]
    assert rank(v, DAYS[1], holding(), return_1=.05) == [B, A]
    assert rank(variant(Trial.LEADER), DAYS[0], holding(), momentum_5=.03) == [A, B]
    v = variant(Trial.EXPAND)
    rank(v, DAYS[0], holding())
    assert v.finish(DAYS[0], {A: .3, B: .6}, holding(), {}) == pytest.approx({A: .3, B: .7})
    v.market[DAYS[1]].regime = Regime.WEAK
    assert v.finish(DAYS[1], {A: .3, B: .6}, holding(), {}) == {A: .3, B: .6}


def test_recovery_interventions_distinguish_sale_from_partial_and_respect_exits():
    v, book = variant(Trial.REST), holding()
    v.settle(book)
    v.settle(book)
    assert not v.blocked
    for _ in range(5):
        v.settle(new_book(10000))
        assert v.filter_new(A, {})
    v.settle(new_book(10000))
    assert not v.filter_new(A, {})
    assert variant(Trial.WAIT).filter_new(A, dict(momentum_5=-.04))
    v = variant(Trial.TIME)
    v.settle(book)
    plan = RankedTargets(ranked=[B], slots=1, exposure=.9)
    rows = {A: dict(momentum_60=.2)}
    assert v.ranking(DAYS[0], plan, {A: dict(holdingCalendarDays=10)}, rows) == [A, B]
    v.history[A][-1] = -.07
    assert v.ranking(DAYS[0], plan, {A: dict(holdingCalendarDays=10)}, rows) == [B]


def test_opening_replay_uses_live_bounds_capacity_and_never_daily_fallback(tmp_path):
    daily = SimpleNamespace(root=tmp_path, openings=lambda *args: pytest.fail("禁止用日线代替五分钟"))
    tape = OpeningTape(daily, DAYS)
    tape.minutes.data[A] = {DAYS[1]: {"first": dict(open=10., low=9.8, high=10.001, close=10., volume=2000)}}
    tape.minutes.data[B] = {}
    end = datetime.fromisoformat(DAYS[1]).replace(hour=9, minute=35, tzinfo=SHANGHAI)
    book, weights = new_book(10000), {A: .6, B: .3}
    raw = tape.openings(DAYS[1], weights.keys())
    forward = deepcopy(book)
    expected = cross_live.match_targets(forward, weights, raw, end, None)
    trades, retry = tape.match(book, weights, raw, end, None)
    assert (trades, retry) == expected and book == forward
    assert trades[0]["quantity"] == 100 and trades[0]["price"] == 10.001
    assert trades[1]["fillStatus"] == "UNFILLED" and tape.gaps == {B: {DAYS[1]}}


def test_archive_check_only_allows_improved_coverage_with_identical_ledger():
    archive = dict(curve=[[DAYS[0], 1., 1.]], orders=[], strategy=dict(unresolvedActionDays=3, fills=1))
    row = dict(series=[1.], orders=[], metrics=dict(unresolvedActionDays=0, fills=1))
    cross_trial.verify(row, archive)
    for altered in (dict(series=[1.01]), dict(orders=[{}]), dict(metrics=dict(unresolvedActionDays=4, fills=1))):
        with pytest.raises(ValueError, match="不一致"):
            cross_trial.verify(dict(row, **altered), archive)


def test_ten_session_windows_preserve_previous_close_denominator():
    from finscope_market_data.paper.cross_trial_report import windows

    days = list(range(15))
    rows = windows(days, [1.] * 4 + [1.1] * 10 + [1.21], [1.] * 15, [1.] * 15)
    assert [(r["start"], r["end"]) for r in rows] == [(0, 9), (5, 14)]
    assert [r["net"] for r in rows] == pytest.approx([.1, .1])


def test_trial_endpoint_joins_only_matching_frozen_input_and_training_omits_holdout(tmp_path):
    import json
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from finscope_market_data.paper import cross_job, cross_trial_report
    from finscope_market_data.paper.alpha_daily import save
    from finscope_market_data.paper.lab import PaperLab

    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    job = cross_job.enqueue(lab.jobs, DAYS[-1])["jobId"]
    program = dict(family="RESIDUAL")
    request = dict(programs=[program], portfolioAware=True, researchDate=DAYS[-1], capital=10000)
    with lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE',request=? WHERE id=?", (json.dumps(request), job))
        cross_job.save(db, job, dict(studies=dict(RESIDUAL=dict(versions=[], selection=dict(names={})))))
    path = cross_trial_report.path_for(tmp_path, job)
    path.parent.mkdir(exist_ok=True)
    review = dict(closed=0, closedNet=0., openNet=0., giveback=0., unallocated=0., lossFromEntry=0, turnedLoss=0)
    metrics = dict(net=0., fees=0., fills=0, maximumDrawdown=0., meanExposure=0.)
    arm = dict(label="原策略", rule="BASE", description="测试", orders=[], reason=None, review=review,
               metrics=metrics, series=[1.])
    gap = dict(arm, reason="缺行情", gaps=[["2026-12-01", A]])
    phase = dict(days=[DAYS[0]], minute=[arm, gap], benchmark=[1.], originalUnresolved=0)
    data = dict(job=job, asOf=DAYS[-1], capital=10000, fingerprint=cross_trial.fingerprint(program),
                created="2026-12-05T14:00:00+08:00",
                phases=dict(development=phase, holdout=dict(phase, minute=[dict(arm, label="留出秘密")])))
    save(path, data)
    app = FastAPI()
    app.include_router(lab.routes())
    client = TestClient(app)
    url = "/v1/paper/versions/desk-studies"
    payload = dict(mode="alphaTrial", version=1, trialPhase="development", researchJob=job)
    response = client.post(url, json=payload)
    assert response.status_code == 200
    first, second = response.json()["rows"]
    assert first["changes"] == [] and "net" not in second and "orders" not in first
    assert "留出秘密" not in response.text
    assert client.post(url, json=dict(payload, trialPhase="other")).status_code == 422
    parent = dict(program=program, job=job, capital=10000, through=DAYS[-1])
    cutoff = datetime.fromisoformat(data["created"])
    assert cross_trial_report.development_reference(tmp_path, parent, cutoff) is None
    evidence = cross_trial_report.development_reference(tmp_path, parent, cutoff.replace(hour=15))
    assert len(evidence["rows"]) == 1 and "留出秘密" not in str(evidence)
    for changed in (dict(fingerprint="old"), dict(capital=20000), dict(asOf=DAYS[0])):
        save(path, dict(data, **changed))
        assert client.post(url, json=payload).status_code == 422


def test_replay_supplements_only_verified_dates_and_rejects_wrong_symbol(tmp_path, monkeypatch):
    from finscope_market_data.paper.cross_trial_tape import TrialDailyTape
    from finscope_market_data.paper.alpha_daily import save

    monkeypatch.setattr(cross_trial.cross_daily_execution.TdxDailyPackageService, "fetch", lambda *_: [])
    tape = TrialDailyTape(tmp_path, DAYS, {}, DAYS[0], DAYS[-1], False)
    directory = tmp_path / "strategy-trials" / "actions"
    directory.mkdir(parents=True)
    data = dict(instrumentCode=A + ".SH", fromDate=DAYS[0], throughDate=DAYS[-1], status="COVERED",
                exDates=[DAYS[2]])
    for code in (A, B):
        save(directory / f"{code}-{DAYS[0]}-{DAYS[-1]}.json", data)
    assert tape.actions(A, DAYS[0]) == []
    assert tape.actions(A, DAYS[2]) is None
    assert tape.actions(A, "2026-12-07") is None
    with pytest.raises(ValueError, match="权益核验范围"):
        tape.actions(B, DAYS[1])


def test_new_minute_target_fills_before_matching_and_does_not_repeat_failed_fetch(tmp_path, monkeypatch):
    tape = OpeningTape(SimpleNamespace(root=tmp_path), DAYS, fill=True)
    tape.minutes.data = {A: {}, B: {}}
    calls = []

    def prepare(wanted, fill):
        calls.append(wanted)
        tape.minutes.data[A][DAYS[1]] = dict(first=dict(low=9., high=11., open=10., close=10., volume=1000))

    monkeypatch.setattr(tape, "prepare", prepare)
    assert tape.openings(DAYS[1], {A, B}).keys() == {A}
    assert tape.openings(DAYS[1], {A, B}).keys() == {A}
    assert calls == [{A: DAYS[1:], B: DAYS[1:]}]
