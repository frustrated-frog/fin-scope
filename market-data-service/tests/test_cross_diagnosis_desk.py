import json
from datetime import datetime

import test_cross_diagnosis_books as fixtures

from finscope_market_data.paper import cross_diagnosis_desk as desk
from finscope_market_data.paper.engine import SHANGHAI

experiment = fixtures.experiment


def test_reading_from_either_job_returns_the_same_sanitized_comparison_without_side_effects(experiment):
    lab, _, _, _ = experiment
    job = desk.books.register(lab, 46)
    with lab.db() as db:
        db.execute("PRAGMA query_only=ON")

        def read(j):
            return desk.report(db, lab, j, "DISCLOSURE", "daily", datetime.now(SHANGHAI))

        result = read(46)
        assert result == read(job)
        assert result["job"] == job and result["versions"] == [1, 2]
        assert result["eligible"] and result["phases"]["holdout"]["test"]["met"] is False
        raw = json.dumps(result)
        assert "def decide" not in raw and "orders" not in raw and "sessions" not in raw
        path = desk.plan.folder(lab.path.parent, 46) / "history.json"
        path.write_text("{}")
        assert set(read(46)) == {"reason"}


def test_only_verified_partial_windows_and_bounded_gaps_are_returned(experiment):
    lab, _, sealed, _ = experiment
    folder = desk.plan.folder(lab.path.parent, 46)
    (folder / "history.json").unlink()
    failure = {
        "reason": "未核平",
        "gaps": {"development": {"openingGaps": {"600001": ["2026-11-02"] * 5}, "unresolved": []}},
        "phases": {"development": {"reason": "缺少开盘行情"}, "holdout": {"test": {"netGap": 20}}},
    }
    file = folder / ("blocked-" + desk.archive.digest(failure) + ".json")
    desk.archive.publish(file, {"plan": sealed["digest"]}, datetime.now(SHANGHAI), failure)
    with lab.db() as db:
        result = desk.report(db, lab, 46, "DISCLOSURE", "daily", datetime.now(SHANGHAI))
        assert result["phases"] == failure["phases"] and "versions" not in result
        gap = result["gaps"]["development"]
        assert gap["openings"] == 5 and len(gap["examples"]) == 3
        assert desk.report(db, lab, 46, "WRONG", "daily", datetime.now(SHANGHAI)).keys() == {"reason"}
