from contextlib import closing
import sqlite3

import pytest

from finscope_market_data import research_archive
from finscope_market_data.long_horizon import archive, desk, forward, forward_inputs as inputs, forward_preflight as check
from test_long_horizon_forward import BASE, clock, frozen, local, series
from test_long_horizon_quality_study import prepare

DAY = "2026-12-31"
LAST = "2027-01-04T09:14:59"


def add_values(root, day=DAY, fetched="2026-12-31T17:00", n=3500):
    path = root / archive.DB_NAME
    path.parent.mkdir(exist_ok=True, parents=True)
    rows = [(f"{i:06d}", "fixture", 1e9, 15, 2) for i in range(n)]
    research_archive.save(path, "valuation", day, rows, fetched)
    return path


def add_prices(root):
    folder = root / archive.FOLDER / "batches"
    folder.mkdir(exist_ok=True, parents=True)
    paths = [folder / (d.replace("-", "") + ".zip") for d in inputs.warm_days(inputs.FIRST)]
    for path in paths:
        path.write_bytes(b"stub")
    return paths


def test_preview_only_reads_completed_sessions_and_never_creates_a_receipt(tmp_path, clock, frozen, monkeypatch):
    clock("2026-12-28T14:59:59")
    days = inputs.warm_days(inputs.FIRST)
    prices = add_prices(tmp_path)
    prices[0].unlink()
    prices[1].write_bytes(b"")
    prices[2].unlink()
    prices[2].symlink_to(prices[3])
    pool = tmp_path / "paper-cross-daily-packages"
    pool.mkdir()
    (pool / prices[0].name).write_bytes(b"cached")
    (pool / prices[1].name).write_bytes(b"ignored")
    prices[4].unlink()
    add_values(tmp_path, "2026-12-25", "2026-12-25T22:00")
    add_values(tmp_path, "2026-12-28", "2026-12-28T14:00")
    # Even a future database path must not be opened until the signal session closes.
    (tmp_path / archive.FOLDER / archive.DB_NAME).symlink_to(tmp_path / archive.DB_NAME)
    monkeypatch.setattr(check.market, "prices", lambda *_: pytest.fail("preview decoded quote files"))
    status = forward.report(tmp_path, BASE)
    info = check.preview(tmp_path, status)["preflight"]
    assert info["registration"] == frozen["digest"]
    assert info["quotes"] == dict(archived=53, invalid=list(days[1:3]), waiting=list(days[-4:]),
                                   cached=[days[0]], missing=[days[4]])
    assert info["valuation"] == dict(day=DAY, source=None, state="WAIT_CLOSE", rows=0, fetched=None,
                                     cutoff="2027-01-04T09:15:00+08:00")
    assert len(info["recent"]) == 20
    assert info["recent"][-1]["day"] == "2026-12-25" and info["recent"][-1]["state"] == "ON_TIME"
    assert forward.report(tmp_path, BASE) == status
    assert not (inputs.folder(tmp_path) / "captures").exists()


@pytest.mark.parametrize("stamp, expected", [
    ("2026-12-31T14:59:59", "INVALID"), ("2026-12-31T07:00:00Z", "ON_TIME"),
    (LAST, "ON_TIME"), ("2027-01-04T09:15:00", "LATE"), ("2027-01-05T00:00:00", "INVALID"),
    ("2027-01-01", "INVALID"), ("invalid", "INVALID"),
])
def test_timestamp_bounds_are_shanghai_close_inclusive_and_cutoff_exclusive(clock, stamp, expected):
    record = check.valuation(DAY, (stamp, 3500, 3500), local("2027-01-04T09:15"))
    assert record["state"] == expected


def test_cached_valuations_are_distinct_and_cannot_hide_a_broken_study_partition(tmp_path, clock, frozen):
    clock(LAST)
    state = forward.report(tmp_path, BASE)
    assert check.inspect(tmp_path, state)["valuation"]["state"] == "WAIT_INPUT"
    assert not (tmp_path / archive.DB_NAME).exists()
    add_values(tmp_path)
    value = check.inspect(tmp_path, state)["valuation"]
    assert value["state"] == "ON_TIME" and value["source"] == "cache"
    path = add_values(tmp_path / archive.FOLDER, n=3501)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM valuation WHERE code='000100'")
    info = check.inspect(tmp_path, state)
    assert info["valuation"]["state"] == "INVALID" and info["valuation"]["source"] == "archive"
    assert info["recent"][-1]["state"] == "ON_TIME"
    path.write_bytes(b"broken")
    preview = check.preview(tmp_path, state)
    assert "preflightError" in preview and "preflight" not in preview
    assert preview["captured"] == 0 and preview["digest"] == frozen["digest"]
    assert "preflightError" not in state


def test_no_preview_after_cutoff_or_without_a_known_calendar(tmp_path, clock, frozen):
    status = forward.report(tmp_path, BASE)
    clock("2027-01-04T09:15")
    assert "preflightError" in check.preview(tmp_path, status)
    pending = dict(status, upcoming=None)
    assert check.preview(tmp_path, pending) == pending
    current = forward.report(tmp_path, BASE)
    assert current["missed"] == [DAY]
    assert check.inspect(tmp_path, current)["day"] == "2027-01-29"
    assert check.valuation(DAY, None, inputs.now())["state"] == "MISSING"
    assert check.valuation(DAY, ("2026-12-31T19:00", 3499, 3499), inputs.now())["state"] == "INVALID"


def test_decode_does_not_join_across_a_missing_day_or_read_future_quotes(tmp_path, clock, frozen, monkeypatch):
    paths = add_prices(tmp_path)
    paths[4].unlink()
    spans = []
    days = inputs.warm_days(inputs.FIRST)
    monkeypatch.setattr(check.market, "prices", lambda _, d: spans.append(d))
    info = check.inspect(tmp_path, forward.report(tmp_path, BASE))
    assert check.decode(tmp_path, info) == dict(state="QUOTES_ONLY", decoded=56)
    assert spans == [days[:4], days[5:-4]]


def test_full_decode_exercises_registered_scores_without_capturing(tmp_path, clock, series, frozen, monkeypatch):
    add_prices(tmp_path)
    add_values(tmp_path / archive.FOLDER)
    clock(LAST)
    info = check.inspect(tmp_path, forward.report(tmp_path, BASE))
    assert check.decode(tmp_path, info)["eligible"] >= 100
    assert not (inputs.folder(tmp_path) / "captures").exists()
    original = inputs.snapshot

    def late(*args):
        proof = original(*args)
        clock("2027-01-04T09:15:00")
        return proof

    monkeypatch.setattr(inputs, "snapshot", late)
    with pytest.raises(ValueError, match="超过开盘前留样期限"):
        check.decode(tmp_path, info)
    assert not (inputs.folder(tmp_path) / "captures").exists()


def test_read_only_desk_separates_an_input_failure_from_a_frozen_registration(tmp_path, clock, frozen, monkeypatch):
    status = forward.report(tmp_path, BASE)
    prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(forward, "report", lambda *_: status)
    file = tmp_path / "paper.db"
    view = desk.report(file, inline_income=False)
    assert view["forward"]["preflight"]["registration"] == frozen["digest"]
    assert "preflight" not in status and not (inputs.folder(tmp_path) / "captures").exists()
    (tmp_path / archive.DB_NAME).symlink_to(tmp_path / "outside.db")
    view = desk.report(file)
    assert "forwardError" not in view and "preflight" not in view["forward"]
    assert view["forward"]["preflightError"] and view["forward"]["captured"] == 0
