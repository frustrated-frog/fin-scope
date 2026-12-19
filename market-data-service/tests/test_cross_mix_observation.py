import json
import sqlite3
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_mix as mix
from finscope_market_data.paper import cross_mix_cohort as grid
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


def test_cohort_compares_every_pair_only_over_the_all_member_intersection():
    books = [series(1, DAYS[:6]), series(2, DAYS[1:5]), series(3, DAYS[:4])]
    result = grid.compare_all(books, BASE, DAYS[2:-1], "registered")
    assert result["days"] == 2 and result["base"] == BASE and result["end"] == DAYS[3]
    assert [pair["jobs"] for pair in result["pairs"]] == [[1, 2], [1, 3], [2, 3]]
    for pair in result["pairs"]:
        assert pair["base"] == BASE and pair["end"] == DAYS[3]
        assert pair["combined"]["pnl"] == 4 and pair["days"] == 2
        assert "rows" not in pair and pair["dependence"]["rho"] is None
    # The selected two accounts have one more shared day. It must not enter the cohort detail.
    detail = grid.compare_all(books, BASE, DAYS[2:-1], "registered", {1, 2})["selected"]
    assert [r["day"] for r in detail.pop("rows")] == DAYS[2:4]
    assert detail == result["pairs"][0]
    with pytest.raises(ValueError, match="登记前"):
        grid.compare_all(books, BASE, DAYS[2:-1], "prior")
    with pytest.raises(ValueError, match="日程"):
        grid.compare_all(books, BASE, DAYS[3:], "registered")
    books[2] = series(3, DAYS[:2])
    pending = grid.compare_all(books, BASE, DAYS[2:-1], "registered")
    assert pending["days"] == 0 and "pairs" not in pending


def test_cohort_keeps_all_members_exact_versions_and_separate_cutoffs(tmp_path, monkeypatch):
    lab = SimpleNamespace(path=tmp_path / "test.db")
    archive = cohort()
    archive["members"].reverse()
    registry = watch.path(tmp_path)
    registry.write_text(json.dumps(archive))
    with sqlite3.connect(lab.path) as db:
        db.execute("CREATE TABLE paper_account (id INTEGER)")
    original = lab.path.read_bytes(), registry.read_bytes()
    cutoffs = []
    missing = set()
    corrupt = set()

    def catalog(db, job, second, source, *, pair_only):
        assert source == "forward" and pair_only
        if job not in missing:
            yield {"job": job, "family": "QUALITY"}, {}

    def load(db, lab, info, study, phase, cutoff):
        cutoffs.append(cutoff)
        assert phase == "forward"
        job = info["job"]
        data = series(job, [d for d in DAYS if d <= str(cutoff.date())])
        data.info.update(name=f"策略{job}", version=999 if job in corrupt else job * 2)
        return data

    class Clock(datetime):
        @classmethod
        def now(cls, tz=SHANGHAI):
            return STAMP + timedelta(days=55)

    monkeypatch.setattr(grid, "datetime", Clock)
    monkeypatch.setattr(grid.desk, "catalog", catalog)
    monkeypatch.setattr(grid.desk, "read_series", load)
    prior = grid.report(lab, "prior")
    assert prior["base"] == DAYS[0] and prior["end"] == BASE and prior["days"] == 1
    assert cutoffs == [STAMP] * 3
    assert [m["job"] for m in prior["members"]] == [1, 2, 3]
    cutoffs.clear()
    result = grid.report(lab, "registered")
    assert result["base"] == BASE and result["end"] == DAYS[-2] and result["days"] == watch.HORIZON
    assert all(str(c.date()) == result["registration"]["deadline"] for c in cutoffs)
    assert result["registration"]["pairs"] == len(result["pairs"]) == 3
    assert not any(k in json.dumps(result) for k in ("digest", "holdings", "positionValues", "events"))
    detail = grid.report(lab, "registered", 3, 1)
    assert "pairs" not in detail and len(detail["selected"].pop("rows")) == watch.HORIZON
    assert detail["selected"] == result["pairs"][1]
    for left, right in ((1, 1), (1, 5), (None, 2), (2, None)):
        assert "登记研究" in grid.report(lab, "registered", left, right)["reason"]
    missing.add(2)
    corrupt.add(3)
    blocked = grid.report(lab, "registered")
    assert "暂停" in blocked["reason"] and "pairs" not in blocked
    assert "找不到" in blocked["members"][1]["reason"] and "冻结版本" in blocked["members"][2]["reason"]
    assert "selected" not in grid.report(lab, "registered", 1, 2)
    assert original == (lab.path.read_bytes(), registry.read_bytes())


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
