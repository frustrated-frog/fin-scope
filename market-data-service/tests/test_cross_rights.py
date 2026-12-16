import json
from datetime import datetime

import pytest

from finscope_market_data.paper import cross_rights, cross_trial_report
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.providers.base import ProviderError

DAY = "2026-12-16"
KEY = DAY + "/300735"
OLD = "2026-12-15/300735"


def setup_book(tmp_path, *, personal=False):
    paper = PaperLab(tmp_path / "mock.db", None)
    with paper.db() as db:
        for i in (1, 2):
            book = {"equity": 1234, "positions": {}, "crossPlan": {"day": "2026-12-17"},
                    "entitlements": {k: {"code": "300735", "day": k[:10], "verified": k == OLD,
                                        "events": [], "shares": 100} for k in [KEY, OLD]}}
            if personal:
                book["personalProfile"] = {"gem": False}
            db.execute("INSERT INTO paper_version VALUES(?,?,?,?,?)",
                       (i, str(i), '{"rule":{"crossCadence":"DAILY"}}', "{}", DAY))
            db.execute("INSERT INTO paper_account(id,book,started,status) VALUES (?,?,?,?)",
                       (i, json.dumps(book), DAY, "冻结"))
            point = {"at": DAY + "T15:00:00+08:00", "equity": 1234, "unresolvedActions": [OLD, KEY]}
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (i, point["at"], json.dumps(point)))
    return paper


class Source:
    def __init__(self, **overrides):
        self.calls = []
        self.overrides = overrides

    def fetch(self, symbol, start, end):
        self.calls.append((symbol, str(start), str(end)))
        return {"instrumentCode": symbol, "fromDate": str(start), "throughDate": str(end),
                "exDates": [], "status": "COVERED", "source": "BAOSTOCK_ADJUST_FACTOR", **self.overrides}


@pytest.mark.asyncio
async def test_recover_once_preserves_original_points_and_obeys_cutoff(tmp_path):
    paper = setup_book(tmp_path)
    source = Source()
    with paper.db() as db:
        original = db.execute("SELECT point FROM paper_point WHERE id=1").fetchone()[0]
    await cross_rights.recover(paper, DAY, provider=source)
    await cross_rights.recover(paper, DAY, provider=source)
    assert source.calls == [("300735.SZ", OLD[:10], DAY)]
    with paper.db() as db:
        for i in (1, 2):
            item = db.execute("SELECT revision,book FROM paper_account WHERE id=?", (i,)).fetchone()
            book = json.loads(item[1])
            assert item[0] == 1 and book["crossPlan"]["day"] == "2026-12-17" and book["equity"] == 1234
            assert db.execute("SELECT point FROM paper_point WHERE id=?", (i,)).fetchone()[0] == original
            point = json.loads(original)
            cross_rights.reconcile(db, i, [point], cutoff=datetime.fromisoformat("2025-01-01T00:00:00+08:00"))
            assert point["unresolvedActions"] == [OLD, KEY]
            cross_rights.reconcile(db, i, [point])
            assert not point["unresolvedActions"] and set(point["confirmedEmpty"]) == {OLD, KEY}


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [{"instrumentCode": "600000.SH"}, {"status": "PARTIAL"},
                                      {"throughDate": "2026-12-15"}, {"exDates": None}, {"exDates": ["bad"]}])
async def test_no_inference_on_bad_response(tmp_path, invalid):
    paper = setup_book(tmp_path)
    await cross_rights.recover(paper, DAY, provider=Source(**invalid))
    assert len(cross_rights.requests(paper, DAY)["300735"]) == 4


@pytest.mark.asyncio
async def test_event_conflict_failure_and_concurrent_booking_remain_pending(tmp_path):
    paper = setup_book(tmp_path)
    with paper.db() as db:
        db.execute("""UPDATE paper_account SET book=json_set(book,? ,1) WHERE id=1""",
                   ('$.entitlements."' + OLD + '".conflict',))

    class Race(Source):
        def fetch(self, symbol, start, end):
            with paper.db() as db:
                db.execute("UPDATE paper_account SET revision=revision+1 WHERE id=2")
            return super().fetch(symbol, start, end)

    class Unavailable:
        def fetch(self, *_):
            raise ProviderError("ERROR", "unavailable")

    await cross_rights.recover(paper, DAY, provider=Unavailable())
    await cross_rights.recover(paper, DAY, provider=Race(exDates=[DAY]))
    assert len(cross_rights.requests(paper, DAY)["300735"]) == 3
    await cross_rights.recover(paper, DAY, provider=Source(exDates=[DAY]))
    with paper.db() as db:
        for i in (1, 2):
            point = {"unresolvedActions": [OLD, KEY]}
            cross_rights.reconcile(db, i, [point])
            assert point["unresolvedActions"] == ([OLD, KEY] if i == 1 else [KEY])


@pytest.mark.asyncio
async def test_independent_market_recovery_skips_private_books(tmp_path):
    paper = setup_book(tmp_path, personal=True)
    assert not await cross_rights.recover(paper, DAY, provider=Source())


@pytest.mark.asyncio
async def test_window_valid_after_confirmation_without_changing_close_marks(tmp_path, monkeypatch):
    paper = setup_book(tmp_path)
    dates = ["2026-12-" + str(d).zfill(2) for d in (3, 4, 7, 8, 9, 10, 11, 14, 15)]
    versions = [{"id": i, "started": "2026-12-02T18:00:00+08:00", "control": i == 2, "capital": 1000} for i in (1, 2)]
    monkeypatch.setattr(cross_trial_report.performance_ledger, "benchmark_levels",
                        lambda store, days, base: dict.fromkeys(days, base))
    with paper.db() as db:
        for day in dates:
            for i in (1, 2):
                db.execute("INSERT INTO paper_point VALUES (?,?,?)", (i, day + "T15:00:00+08:00", '{"equity":1000}'))
        assert not cross_trial_report.prospective_validation(db, versions, None)["windows"]
    await cross_rights.recover(paper, DAY, provider=Source())
    with paper.db() as db:
        windows = cross_trial_report.prospective_validation(db, versions, None)["windows"]
        assert windows[0]["net"] == pytest.approx(.234)
