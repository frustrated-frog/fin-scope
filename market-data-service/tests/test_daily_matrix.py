from datetime import datetime
import json

from finscope_market_data.discovery.daily_matrix import MatrixQuery, query, slices


def archive(directory, day, retrieved, rows):
    (directory / (day + ".json")).write_text(json.dumps(dict(
        as_of_date=day, retrieved_at=retrieved, policy_version="v1", candidates=rows)))


def test_publication_cutoff_membership_and_missing_values(tmp_path):
    archive(tmp_path, "2026-11-26", "2026-11-26T12:15:00", [
        dict(code=str(i), name="股票" + str(i), price=10, factors={"return_1": 0}) for i in range(40)])
    archive(tmp_path, "2026-11-27", "2026-11-30T10:15:00", [dict(code="new", name="新成员")])
    intraday = datetime.fromisoformat("2026-11-26T14:59:00+08:00")
    assert not query(tmp_path, MatrixQuery(), intraday)["rows"]
    now = datetime.fromisoformat("2026-11-30T16:00:00+08:00")
    old = query(tmp_path, MatrixQuery(asOf=datetime.fromisoformat("2026-11-29T10:00:00+08:00")), now)
    assert len(old["rows"]) == 40 and old["fields"][0]["count"] == 40
    assert all(f["count"] == 0 for f in old["fields"][1:])
    assert old["timeline"] == [{"day": "2026-11-26", "count": 40}]
    assert query(tmp_path, MatrixQuery(day="2026-11-27", asOf=intraday), now)["day"] is None
    latest = query(tmp_path, MatrixQuery(), now)
    assert latest["rows"][0]["values"]["return_1"] is None and len(latest["rows"]) == 1
    assert len(list(slices(tmp_path, "2026-11-26", "2026-11-27", now))) == 2
