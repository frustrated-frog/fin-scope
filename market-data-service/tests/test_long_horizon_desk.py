import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.long_horizon import archive, desk, income_public, protocol, results, style_funds
from finscope_market_data.paper.lab import PaperLab

ROUTE = "/v1/paper/versions/desk-studies"
QUERY = {"mode": "longHorizon", "version": 1}


def test_income_endpoint_is_closed_to_commands_and_bound_to_the_main_archives(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", None)
    app = FastAPI()
    app.include_router(lab.routes())
    query = dict(mode="longHorizonIncome", version=1)
    with TestClient(app) as client:
        assert client.post(ROUTE, json=query).json()["status"] == "NOT_RUN"
        assert not (tmp_path / archive.FOLDER).exists()
        for change in (dict(version=2), dict(date="2026-02-02"), dict(capital=10000), dict(accountIds=[4])):
            assert client.post(ROUTE, json=dict(query, **change)).status_code == 422
        monkeypatch.setattr(income_public, "available", lambda *_: True)
        monkeypatch.setattr(results, "read", lambda *_: {"digest": "original"})
        monkeypatch.setattr(style_funds, "read", lambda *_: {"digest": "fund"})
        monkeypatch.setattr(income_public, "public", lambda *_: {"digest": "income"})
        assert client.post(ROUTE, json=query).json() == dict(status="READY", through=str(protocol.END),
                                                            baseline="original", styles="fund",
                                                            incomeStrength={"digest": "income"})
        monkeypatch.setattr(style_funds, "read", lambda *_: None)
        assert client.post(ROUTE, json=query).status_code == 422


def records():
    first = dict(start="2025-12-01", end="2025-12-08", days=6, benchmark=-.05, capital=10000,
                 strategy=dict(net=-.10, fees=90., fills=3, maximumDrawdown=.14, meanExposure=.75))
    last = dict(start="2026-01-05", end="2026-01-09", days=5, benchmark=.10, capital=10000,
                strategy=dict(net=0., fees=0., fills=0, unresolvedActionDays=3))
    return dict(development=first, holdout=last)


def test_archive_counts_one_method_per_study_and_retains_unresolved_and_idle_results(tmp_path):
    path = tmp_path / "paper.db"
    request = dict(crossSection=True, dynamicUniverse=True, direction={"pool": "MARKET_DAILY"})
    rows = records()
    result = dict(studies={"one": dict(name="甲", execution=rows, dailyExecution=rows)})
    bad = records()
    bad["holdout"]["start"] = "2025-12-06"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE paper_job(id INTEGER PRIMARY KEY, request TEXT, state TEXT)")
        db.execute("CREATE TABLE paper_walk_result(job INTEGER PRIMARY KEY, result TEXT)")
        for job in range(1, 7):
            payload = dict(request, dynamicUniverse=job != 4)
            db.execute("INSERT INTO paper_job VALUES(?,?,?)",
                       (job, json.dumps(payload), "PENDING" if job == 5 else "DONE"))
            if job == 3:
                continue
            data = result if job != 6 else dict(studies={"bad": dict(dailyExecution=bad)})
            db.execute("INSERT INTO paper_walk_result VALUES(?,?)", (job, json.dumps(data)))
    digest = archive.fingerprint(path.read_bytes())
    view = desk.archive(path)
    assert archive.fingerprint(path.read_bytes()) == digest
    assert view["skipped"] == 2
    assert [row["job"] for row in view["rows"]] == [2, 1]
    first, last = view["summary"]["development"], view["summary"]["holdout"]
    assert first["losses"] == first["lossesWithoutFees"] == 2
    assert first["intervals"] == 1 and first["medianNet"] == -.1
    assert last["pending"] == last["idle"] == 2
    assert view["rows"][0]["development"]["drawdown"] == -.14
    assert view["rows"][0]["holdout"]["control"] is None


def test_report_route_reads_only_the_registered_cutoff_and_detects_corruption(tmp_path):
    path = tmp_path / "paper.db"
    lab = PaperLab(path, None)
    app = FastAPI()
    app.include_router(lab.routes())
    with TestClient(app) as client:
        before = client.post(ROUTE, json=QUERY)
        assert before.status_code == 200 and before.json()["status"] == "NOT_RUN"
        assert not (tmp_path / archive.FOLDER).exists()
        for change in (dict(version=2), dict(date="2025-01-02"), dict(capital=50000)):
            assert client.post(ROUTE, json=dict(QUERY, **change)).status_code == 422
        data = dict(version=protocol.VERSION, dates=[protocol.FIRST_SIGNAL, str(protocol.END)],
                    coverage=dict(inputDigest=archive.fingerprint(archive.canonical({}))))
        saved = results.save(tmp_path, protocol.END, data, {}, {})
        output = client.post(ROUTE, json=QUERY).json()
        assert output["status"] == "READY" and output["study"] == data and "evidence" not in output
        assert output["digest"] == saved["digest"]
        (results.location(tmp_path, protocol.END) / "report.json").write_text("broken")
        assert client.post(ROUTE, json=QUERY).status_code == 422


def test_archive_reuses_only_identical_completed_rows_and_does_not_share_mutable_values(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE paper_job(id INTEGER PRIMARY KEY, request TEXT, state TEXT)")
    db.execute("CREATE TABLE paper_walk_result(job INTEGER PRIMARY KEY, result TEXT)")
    request = dict(crossSection=True, dynamicUniverse=True, direction={"pool": "MARKET_DAILY"})
    db.execute("INSERT INTO paper_job VALUES(528,?,'DONE')", (json.dumps(request),))
    example = json.dumps(dict(studies={"one": dict(name="cache test", execution=records())}))
    db.execute("INSERT INTO paper_walk_result VALUES(528,?)", (example,))
    decode, seen = desk.extract, []

    def count(job, raw):
        seen.append(job)
        return decode(job, raw)

    monkeypatch.setattr(desk, "extract", count)
    first = desk.from_db(db)[0][0]
    first["development"]["net"] = 99.
    assert desk.from_db(db)[0][0]["development"]["net"] == -.1
    assert seen == [528]
    db.execute("UPDATE paper_walk_result SET result=?", (example.replace("cache test", "other test"),))
    assert desk.from_db(db)[0][0]["name"] == "other test"
    assert seen == [528, 528]
    db.execute("UPDATE paper_walk_result SET result=?", (b'\xff',))
    assert desk.from_db(db) == ([], 1, False)
    db.execute("UPDATE paper_job SET state='WAITING_DATA'")
    assert desk.from_db(db) == ([], 0, False)
    db.close()


def test_duplicate_wealth_missing_bars_idle_and_pending_are_not_additional_wins():
    def side(job, *, net=.03, capital=10000, length=21, pending=0, targets=4, middle=1., corrupt=False):
        series = [[f"2026-01-{day:02d}", middle if day == 2 else 1., job] for day in range(1, length + 1)]
        series[-1][1] = 1 + net
        if corrupt:
            series[3][0] = series[2][0]
        stock = dict(net=net, fills=2 if targets else 0, fees=5, unresolvedActionDays=pending, targets=targets)
        window = dict(start=series[0][0], end=series[-1][0], curve=series, days=length, benchmark=.01,
                      capital=capital, strategy=stock)
        return dict(job=job, holdout=desk.side(window))

    rows = [side(10, pending=1), side(9), side(8), side(7, middle=.95), side(6, capital=20000),
            side(5, length=20, net=.01), side(4, targets=0, net=0), side(3, corrupt=True), side(2, net=-.01)]
    assert desk.distinct(rows, "holdout") == dict(count=5, wins=3, longer=4, longerWins=3, noTargets=1)
    assert rows[2]["holdout"]["sameAs"] == 9
    assert [r["job"] for r in rows if r["holdout"]["distinct"]] == [9, 7, 6, 5, 2]
    assert all("path" not in r["holdout"] for r in rows)


def test_curve_key_rejects_missing_and_mismatched_closes_without_dropping_old_rows():
    original = records()["holdout"]
    assert desk.side(original)["targets"] is None
    for curve in ([], [[str(i), 1] for i in range(5)], [["2026-01-05", float("nan")]] * 5,
                  [[f"2026-01-0{i}", 1.03] for i in range(5, 10)]):
        assert desk.curve_key(dict(original, curve=curve), 0.) is None


def test_online_page_skips_unrelated_evidence_and_old_callers_keep_complete_result(tmp_path, monkeypatch):
    from finscope_market_data.long_horizon import early_public, earnings_check, forward, notice_review, starts

    lab = PaperLab(tmp_path / "paper.db", None)
    app = FastAPI()
    app.include_router(lab.routes())
    with TestClient(app) as client:
        overview = dict(QUERY, horizonSection="overview")
        empty = client.post(ROUTE, json=overview).json()
        assert empty["status"] == "NOT_RUN" and empty["archive"]["rows"] == []
        for bad in (dict(QUERY, horizonSection=None), dict(QUERY, horizonSection="invalid"),
                    dict(overview, date="2026-12-25"), dict(overview, mode="longHorizonFactors"),
                    dict(overview, mode="minuteSources")):
            assert client.post(ROUTE, json=bad).status_code == 422
        calls = []
        monkeypatch.setattr(results, "read", lambda *a, **kw: dict(digest="base", study={"dates": []}))
        monkeypatch.setattr(style_funds, "read", lambda *a, **kw: dict(digest="styles"))
        monkeypatch.setattr(notice_review, "public", lambda *a: {})
        monkeypatch.setattr(starts, "read", lambda *a, **k: {"launches": []})
        monkeypatch.setattr(earnings_check, "read", lambda *a: None)
        monkeypatch.setattr(forward, "report", lambda *a: None)
        monkeypatch.setattr(desk, "archive", lambda path: calls.append("archive") or {"rows": []})
        monkeypatch.setattr(desk, "add_quality", lambda root, record: calls.append("quality"))
        monkeypatch.setattr(early_public, "public", lambda root: calls.append("earlier") or {"valid": True})
        for page in ("overview", "quality", "earlier", "archive"):
            calls.clear()
            data = client.post(ROUTE, json=dict(overview, horizonSection=page)).json()
            assert data["horizonSection"] == page and data["digest"] == "base"
            assert ("archive" in data) == (page == "archive")
            assert calls == ([] if page == "overview" else [page])
        calls.clear()
        full = client.post(ROUTE, json=QUERY).json()
        assert "horizonSection" not in full and full["earlier"]["valid"]
        assert set(calls) == {"quality", "earlier", "archive"}
