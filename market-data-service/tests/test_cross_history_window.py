from contextlib import closing
from datetime import date, datetime
import sqlite3
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_discovery, cross_history_window as history
from finscope_market_data.research_archive import SCHEMA
from finscope_market_data.research_calendar import sessions
from finscope_market_data.risk_factors import BENCHMARK

CUTOFF = datetime.fromisoformat("2026-12-25T15:00:00+08:00")
DAYS = list(sessions(date(2025, 12, 1), CUTOFF.date()))
DAILY = dict(dailyPython=True, researchDate=DAYS[-1])
BAR = (10, 10, "QFQ", 1)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "MIN_UNIVERSE", 3)
    cache = tmp_path / "paper-cross-daily-packages"
    cache.mkdir()
    index = {day: BAR for day in DAYS}
    with closing(sqlite3.connect(tmp_path / history.DB_NAME)) as db:
        db.executescript(SCHEMA)
        for day in DAYS:
            db.execute("INSERT INTO partition_log VALUES('valuation',?,?,3)", (day, day))
            for code in ("000001", "000002", "000003"):
                db.execute("INSERT INTO valuation(day, code) VALUES(?,?)", (day, code))
            (cache / (day.replace("-", "") + ".zip")).write_bytes(b"daily")
        db.commit()
        lab = SimpleNamespace(path=tmp_path / "paper.db",
                              index_store=SimpleNamespace(research_prices=lambda *_: {BENCHMARK: index}))
        yield lab, db, cache, index


def options(lab, **changes):
    return history.options(lab, {**DAILY, **changes}, DAYS[0], DAYS[-1], CUTOFF)


def test_evening_window_fetches_late_package_before_freezing(archive, monkeypatch):
    from finscope_market_data.paper import cross_daily_execution
    from finscope_market_data.providers.base import ProviderError

    lab, _, cache, _ = archive
    latest = cache / (DAYS[-1].replace("-", "") + ".zip")
    latest.unlink()

    def unavailable(day):
        assert day == CUTOFF.date()
        raise ProviderError("PACKAGE_CONNECTION_ERROR", "missing")

    source = SimpleNamespace(fetch=unavailable)
    monkeypatch.setattr(cross_daily_execution, "daily_packages", lambda root: source)
    with pytest.raises(history.PendingWindow, match="盘后包"):
        options(lab, independentDaily=True)
    source.fetch = lambda day: latest.write_bytes(b"daily")
    assert options(lab, independentDaily=True)[0]["sessions"] == 240


def test_full_window_is_contiguous_and_shrinks_only_before_freeze(archive):
    lab, db, cache, index = archive
    windows = options(lab)
    assert [w["sessions"] for w in windows] == [240, 180, 120]
    assert windows[0] == history.describe(DAYS[-240:], 60)
    assert windows[0]["start"] == "2025-12-30"
    assert windows[0]["holdoutStart"] == "2026-09-28"
    index[DAYS[-218]] = None
    assert [w["sessions"] for w in options(lab)] == [217, 180, 120]
    (cache / (DAYS[-181].replace("-", "") + ".zip")).unlink()
    assert [w["sessions"] for w in options(lab)] == [180, 120]
    db.execute("DELETE FROM valuation WHERE day=? AND code='000002'", (DAYS[-121],))
    db.commit()
    assert options(lab) == [history.describe(DAYS[-120:], 30)]
    db.execute("DELETE FROM partition_log WHERE day=?", (DAYS[-40],))
    db.commit()
    assert options(lab) == []


def test_preexisting_jobs_short_local_archives_and_cutoffs(archive):
    lab, _, _, _ = archive
    for key in ("personalStudy", "programs", "dynamicParent", "researchOnly", "direction", "revisionTrigger"):
        assert options(lab, **{key: True}) == []
    assert options(lab, researchDate=DAYS[-2]) == []
    assert options(lab, dailyPython=False) == []
    assert not history.options(lab, DAILY, DAYS[-110], DAYS[-1], CUTOFF)
    assert not history.options(lab, DAILY, DAYS[0], DAYS[-1], datetime.fromisoformat(DAYS[-2]))


def test_guard_checks_frozen_split_coverage_and_resumed_program(archive):
    lab, _, _, _ = archive
    window = options(lab)[0]
    request = dict(DAILY, researchStart=window["start"], direction={"pool": "MARKET_DAILY"},
                   dailyWindow=window, portfolioAware=True, discoveryPlan={"window": window})
    members = list(range(10))
    days = DAYS[-240:]
    panel = SimpleNamespace(days=days, members=dict.fromkeys(days, members),
                            prices={k: dict.fromkeys(days, BAR) for k in members})
    cross_discovery.check_window(request, days)
    assert history.verify(request, panel) == 60
    history.verify_program(window, SimpleNamespace(start=days[0], holdoutDays=60))
    with pytest.raises(ValueError, match="策略程序"):
        history.verify_program(window, SimpleNamespace(start=days[0], holdoutDays=48))
    panel.days = days[:100] + days[101:]
    with pytest.raises(ValueError, match="交易日"):
        history.verify(request, panel)
    with pytest.raises(ValueError, match="交易日"):
        cross_discovery.check_window(request, panel.days)
    panel.days = days
    del panel.members[days[15]]
    with pytest.raises(ValueError, match="估值成员"):
        history.verify(request, panel)
    panel.members[days[15]] = members
    for key in (1, 2):
        del panel.prices[key][days[119]]
    with pytest.raises(ValueError, match="复权日线"):
        history.verify(request, panel)
