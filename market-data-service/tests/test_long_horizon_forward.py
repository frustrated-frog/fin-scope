from dataclasses import replace
from datetime import date, datetime
import json

import pytest

from finscope_market_data.forecast import trading_calendar
from finscope_market_data.long_horizon import archive, forward, forward_inputs as inputs, protocol, starts, statistics
from finscope_market_data.paper import cross_experiment_archive as sealed
from test_long_horizon_verify import quotes

BASE = {"digest": "baseline"}
FIRST_CLOSE = "2026-12-31T15:00:00"
JAN = date(2027, 1, 29)


def test_registered_forward_v2_uses_the_exact_pre_signal_method():
    # Includes all of signals.py, execution.py and ledger.py. Isolate new studies from this method.
    assert inputs.method() == "3a53f713a45b2ce9a04e9cc06dac1c5b2d473b2ea7b7e21482408a7e56c3da96"


def local(clock):
    return datetime.fromisoformat(clock).replace(tzinfo=archive.ZONE)


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(trading_calendar, "_CLOSURES", {2026: trading_calendar._CLOSURES[2026]})
    trading_calendar.extend_verified_year(2027, (("01-01", "01-03"),))
    times = [local("2026-12-27T00:01")]
    monkeypatch.setattr(inputs, "now", lambda: times[0])

    def move(to):
        times[0] = local(to)

    yield move
    trading_calendar.next_session.cache_clear()
    trading_calendar.previous_session.cache_clear()


@pytest.fixture
def frozen(tmp_path, clock):
    return inputs.registration(tmp_path, BASE, freeze=True)


@pytest.fixture
def series(monkeypatch, clock):
    clock("2027-02-28T18:00")
    days = forward.closing_days(date(2027, 2, 26))
    sample = quotes()
    ratios = {d: {} for d in protocol.signals(days)}
    sources = dict(packages={d: "package-" + d for d in days},
                   valuations={d: "ratios-" + d for d in ratios}, distributions={})
    tape = replace(sample, days=days, bars=sample.bars[:len(days)], valuations=ratios, sources=sources,
                   index=sample.index[:len(days)], passive=sample.passive[:len(days)])

    def cut(root, through, sessions):
        n = len(sessions)
        return replace(tape, days=sessions, bars=tape.bars[:n], index=tape.index[:n], passive=tape.passive[:n])

    def captured(root, day, *, download):
        n = days.index(str(day)) + 1
        return replace(tape, days=days[n-61:n], bars=tape.bars[n-61:n])

    def style(root, report):
        return {code: [1.] * len(report["study"]["dates"]) for code in forward.style_funds.FUNDS}

    monkeypatch.setattr(inputs, "closing_tape", captured)
    monkeypatch.setattr(forward, "market_tape", cut)
    monkeypatch.setattr(forward.style_funds, "series", style)
    clock("2026-12-27T12:00")
    return tape


def test_registration_is_write_once_pre_close_and_pins_costs_and_baseline(tmp_path, clock, frozen, monkeypatch):
    assert frozen == inputs.registration(tmp_path, BASE, freeze=True)
    view = forward.report(tmp_path, BASE)
    assert view["upcoming"]["cutoff"] == "2027-01-04T09:15:00+08:00"
    assert not view["captured"] and not view["missed"] and not view["latest"]
    clock(FIRST_CLOSE)
    with pytest.raises(ValueError, match="倒签"):
        inputs.registration(tmp_path / "other", BASE, freeze=True)
    with pytest.raises(ValueError, match="不符"):
        inputs.registration(tmp_path, {"digest": "different"})
    monkeypatch.setattr(inputs.execution, "COMMISSION_RATE", .5)
    with pytest.raises(ValueError, match="参数"):
        inputs.registration(tmp_path, BASE)
    monkeypatch.setattr(inputs, "method", lambda: "different")
    with pytest.raises(ValueError, match="不符"):
        inputs.registration(tmp_path, BASE)


def test_no_network_outside_slot_and_no_late_completion(tmp_path, clock, frozen, monkeypatch):
    calls = []

    def fetch(*args, **kwargs):
        calls.append(True)
        clock("2027-01-04T09:15:00")
        return quotes()

    monkeypatch.setattr(inputs, "closing_tape", fetch)
    for blocked in ("2026-12-31T14:59:59", "2027-01-04T09:15", "2027-01-05T17:00"):
        clock(blocked)
        with pytest.raises(ValueError):
            inputs.capture(tmp_path, frozen, download=True)
    assert not calls
    clock("2027-01-04T09:14:59")
    assert inputs.slot(inputs.now()) == inputs.FIRST
    monkeypatch.setattr(inputs, "snapshot", lambda *_: dict(day=str(inputs.FIRST)))
    monkeypatch.setattr(starts, "monthly_scores", lambda *_: None)
    with pytest.raises(ValueError, match="期限"):
        inputs.capture(tmp_path, frozen)
    assert calls == [True] and not (inputs.folder(tmp_path) / "captures").exists()


def test_explicit_month_end_valuation_never_uses_a_future_quote(tmp_path, clock, monkeypatch):
    calls = []
    monkeypatch.setattr(inputs.market, "valuations", lambda _, days: (calls.append(days) or {}, {}))
    monkeypatch.setattr(inputs.market, "prices", lambda _, days: (calls.append(days) or (), None, None, None, {}))
    tape = inputs.closing_tape(tmp_path, inputs.FIRST)
    assert calls[0] == ("2026-12-31", "2027-01-04")
    assert len(calls[1]) == 61 and calls[1][-1] == tape.days[-1] == "2026-12-31"
    assert inputs.warm_days(date(2021, 12, 31))[-1] == "2021-12-31"


def test_missed_month_breaks_continuous_forward_evidence_even_when_next_is_early(tmp_path, series, frozen, clock):
    clock("2027-01-29T16:00")
    inputs.capture(tmp_path, frozen)
    clock("2027-02-26T17:00")
    result = forward.evaluate(tmp_path, frozen, date(2027, 2, 26))["result"]
    assert result["mode"] == "REPLAY_ONLY" and result["months"] == 2
    assert [row["state"] for row in result["checks"]] == ["MISSING", "MATCH"]
    assert result["firstReview"] is None
    view = forward.report(tmp_path, BASE)
    assert view["captured"] == 1 and view["missed"] == ["2026-12-31"]
    assert view["upcoming"]["open"] and view["latest"]["mode"] == "REPLAY_ONLY"


@pytest.mark.parametrize("change", ["none", "packages", "valuations", "scores"])
def test_capture_only_counts_identical_original_inputs(tmp_path, series, frozen, clock, change):
    clock(FIRST_CLOSE)
    saved = inputs.capture(tmp_path, frozen)
    clock("2027-01-03T18:00")
    assert inputs.capture(tmp_path, frozen) == saved
    if change == "scores":
        series.bars["close"][59, 1] *= .81
        with pytest.raises(ValueError, match="保留原档"):
            inputs.capture(tmp_path, frozen)
    elif change != "none":
        series.sources[change][str(inputs.FIRST)] = "replacement"
    clock("2027-01-29T14:59")
    with pytest.raises(ValueError, match="尚未收盘"):
        forward.evaluate(tmp_path, frozen, JAN)
    clock("2027-01-29T15:05")
    with pytest.raises(ValueError, match="完整月份"):
        forward.evaluate(tmp_path, frozen, date(2027, 2, 26))
    saved = forward.evaluate(tmp_path, frozen, JAN)
    report = forward.report(tmp_path, BASE)["latest"]
    assert report["months"] == 1 and report["firstReview"] is None
    assert report["mode"] == ("SCORES_VERIFIED" if change == "none" else "REPLAY_ONLY")
    assert report["checks"][0]["state"] == ("MATCH" if change == "none" else "CHANGED")
    assert report["accounts"]["EP_ONLY"]["base"]["fills"] > 0
    assert report["digest"] == saved["digest"]
    book = inputs.folder(tmp_path) / "reviews" / (report["proof"] + ".json.gz")
    book.write_bytes(b"broken")
    with pytest.raises(ValueError, match="账本"):
        forward.report(tmp_path, BASE)


def test_even_rehashed_late_receipts_are_rejected(tmp_path, frozen, clock):
    clock("2027-01-05T12:00")
    key = dict(registration=frozen["digest"], signal=str(inputs.FIRST))
    path = inputs.folder(tmp_path) / "captures" / "2026-12-31.json"
    sealed.publish(path, key, local("2027-01-04T09:15"), dict(day=str(inputs.FIRST)))
    with pytest.raises(ValueError, match="期限"):
        forward.report(tmp_path, BASE)
    payload = json.loads(path.read_bytes())
    payload["createdAt"] = local(FIRST_CLOSE).isoformat()
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="不符"):
        forward.report(tmp_path, BASE)


def test_no_hypothesis_reselection_or_repeated_looks(monkeypatch):
    dates = protocol.dates()
    dates = dates[dates.index(protocol.FIRST_SIGNAL):]
    keys = ("EP_ONLY", "L4")
    evidence = {k: dict(base=dict(capital=100, curve=[dict(equity=100 + i / 10) for i in range(len(dates)-1)]))
                for k in keys}
    called = []

    def check(rows, *, family):
        called.append(family)
        return {k: len(rows[k]) for k in family}

    monkeypatch.setattr(statistics, "paired_tests", check)
    funds = {"512890": [1.] * len(dates)}
    assert forward.comparison(dates, evidence, funds, False)["firstReview"] is None
    result = forward.comparison(dates, evidence, funds, True)
    assert result["months"] == 59 and result["firstReview"] == dict.fromkeys(keys, 18)
    assert called == [keys]


def test_same_day_cannot_be_a_completed_historical_window_before_close(monkeypatch):
    class LocalClock:
        @staticmethod
        def now(zone):
            return datetime(2026, 12, 25, 14, 59, tzinfo=zone)

    monkeypatch.setattr(protocol, "datetime", LocalClock)
    with pytest.raises(ValueError, match="截止日"):
        protocol.dates(protocol.END)
    assert protocol.dates(date(2026, 12, 24))[-1] == "2026-12-24"
