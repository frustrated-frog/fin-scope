import sqlite3
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_mix as mix
from finscope_market_data.paper import cross_mix_observation as watch
from finscope_market_data.paper.engine import SHANGHAI

BASE = "2026-10-30"
STAMP = datetime.fromisoformat(BASE + "T18:00:00+08:00")
DAYS = ["2026-10-29", BASE]
for _ in range(watch.HORIZON + 1):
    DAYS.append(str(next_session(date.fromisoformat(DAYS[-1]))))


def series(job, days, slope=1):
    amounts = [10000 + slope * i for i in range(len(days))]
    positions = {
        d: {
            "holdings": {str(job + 600000): 100},
            "positionValues": {str(job + 600000): v},
            "cash": 0.0,
            "receivable": 0.0,
        }
        for d, v in zip(days, amounts, strict=True)
    }
    info = {
        "phase": "forward",
        "source": "forward",
        "job": job,
        "version": job * 2,
        "family": "QUALITY",
        "capital": 10000,
    }
    return mix.series(info, days, amounts, positions, [[] for _ in days[1:]], [1] * len(days))


def cohort():
    return {
        "base": BASE,
        "protocol": watch.PROTOCOL,
        "target": watch.HORIZON,
        "first": DAYS[2],
        "createdAt": STAMP.isoformat(),
        "members": [watch.member(series(i, DAYS[:2]), BASE) for i in range(1, 4)],
    }


def test_register_once_with_all_running_books_before_open(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=SHANGHAI):
            return STAMP

    lab = SimpleNamespace(path=tmp_path / "test.db")
    with sqlite3.connect(lab.path) as db:
        db.executescript("""
            CREATE TABLE paper_account (id INTEGER,lifecycle TEXT);
            INSERT INTO paper_account VALUES (2,'RUNNING'), (4,'RUNNING'), (6,'RUNNING'), (8,'PAUSED');
        """)
    monkeypatch.setattr(watch, "datetime", Clock)
    monkeypatch.setattr(
        watch.desk,
        "catalog",
        lambda *_: [({"job": i}, {"versions": [{"id": i * 2, "control": False}]}) for i in range(1, 5)],
    )
    monkeypatch.setattr(watch.desk, "read_series", lambda db, lab, info, *_: series(info["job"], DAYS[:2]))
    before = lab.path.read_bytes()
    assert watch.register(lab) == cohort()
    monkeypatch.setattr(watch.desk, "catalog", lambda *_: [])
    assert watch.register(lab) == cohort()
    assert lab.path.read_bytes() == before


def test_observation_keeps_original_balance_and_never_counts_pre_registration_returns():
    archive = cohort()
    data = watch.observe(archive, [series(1, DAYS[:2]), series(2, DAYS[:2])], STAMP)
    assert data["days"] == 0 and data["pairs"] == 3 and "combined" not in data
    now = STAMP + timedelta(days=55)
    partial = watch.observe(archive, [series(1, DAYS[:6]), series(2, DAYS[:8])], now)
    assert partial["days"] == 4 and partial["end"] == DAYS[5]
    assert partial["combined"]["opening"] == 20002 and partial["combined"]["pnl"] == 8
    complete = watch.observe(archive, [series(2, DAYS[:-1]), series(1, DAYS[:-1])], now)
    assert complete["days"] == watch.HORIZON and complete["combined"]["pnl"] == 40
    assert complete["end"] == complete["deadline"] and "rows" not in complete
    with pytest.raises(ValueError, match="日程"):
        watch.observe(archive, [series(1, DAYS), series(2, DAYS)], now)


def test_changes_to_membership_or_baseline_invalidate_forward_result():
    for bad in (series(4, DAYS[:4]), series(1, DAYS[:4], slope=3), series(1, DAYS[2:5])):
        with pytest.raises(ValueError, match="预登记|冻结起点"):
            watch.observe(cohort(), [bad, series(2, DAYS[:4])], STAMP + timedelta(days=7))


def test_after_open_registration_future_and_duplicate_members_fail_closed():
    for changes in (
        {"createdAt": DAYS[2] + "T09:30:00+08:00"},
        {"first": DAYS[3]},
        {"target": 10},
        {"members": cohort()["members"] * 2},
        {"createdAt": BASE + "T14:59:00+08:00"},
    ):
        with pytest.raises(ValueError, match="无效"):
            watch.validate(cohort() | changes, STAMP + timedelta(days=5))
    with pytest.raises(ValueError, match="无效"):
        watch.validate(cohort(), STAMP - timedelta(minutes=1))


def test_unverified_calendar_never_generates_fake_future_sessions(monkeypatch):
    monkeypatch.setattr(watch, "next_session", lambda d: next_session(d) if str(d) < DAYS[5] else None)
    out = watch.observe(cohort(), [series(1, DAYS[:4]), series(2, DAYS[:4])], STAMP + timedelta(days=8))
    assert out["deadline"] is None and out["days"] == 2


def test_observation_stops_loading_after_fixed_horizon(tmp_path, monkeypatch):
    archive = cohort()
    monkeypatch.setattr(watch, "get", lambda *_: archive)
    pair = [({"job": j, "family": "QUALITY"}, {}) for j in (1, 2)]

    def fetch(_, lab, pair, cutoff):
        assert cutoff.date().isoformat() == DAYS[-2]
        return [series(1, DAYS[:-1]), series(2, DAYS[:-1])]

    monkeypatch.setattr(watch, "forward_pair", fetch)
    out = watch.observation(None, SimpleNamespace(path=tmp_path / "test.db"), pair, STAMP + timedelta(days=45))
    assert out["days"] == 20
    pair[0][0]["job"] = 4
    assert "未纳入" in watch.observation(None, SimpleNamespace(path=tmp_path / "test.db"), pair, STAMP)["reason"]
