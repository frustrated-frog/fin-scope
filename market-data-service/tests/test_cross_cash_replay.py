import json
from copy import deepcopy
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_tdx_package import package

from finscope_market_data.paper import cross_cash_replay as replay
from finscope_market_data.paper import cross_decay_report, cross_job
from finscope_market_data.paper import cross_experiment_archive as archive
from finscope_market_data.paper.desk_replay import StudyQuery
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.providers.baostock_actions import BaostockActionProvider

DAYS = ["2026-11-02", "2026-11-03", "2026-11-04"]
SCOPE = DAYS[0], DAYS[-1]
CODE = "600519"
NOW = datetime.fromisoformat("2026-11-06T18:00:00+08:00")
INFO = {"job": 1, "family": "QUALITY", "capital": 10000}


def fixture(root, *, weight=0.2, pay=DAYS[-1]):
    folder = root / "paper-cross-daily-packages"
    folder.mkdir()
    for day in DAYS:
        (folder / (day.replace("-", "") + ".zip")).write_bytes(package(date.fromisoformat(day)))
    rights = root / "strategy-trials" / "actions"
    rights.mkdir(parents=True)
    record = {
        "instrumentCode": CODE + ".SH",
        "source": BaostockActionProvider.source,
        "status": "COVERED",
        "fromDate": SCOPE[0],
        "throughDate": SCOPE[1],
        "exDates": [DAYS[-1]],
        "dividends": [{"ex_date": DAYS[-1], "pay_date": pay, "dividend_per_share": 0.085, "per_share_bonus": 0}],
    }
    (rights / f"{CODE}-{SCOPE[0]}-{SCOPE[1]}.json").write_text(json.dumps(record))
    lab = SimpleNamespace(path=root / "paper.db", index_store=SimpleNamespace(load_scoped=lambda *_: None))
    study = {
        "family": "QUALITY",
        "portfolioAware": True,
        "name": "冻结样本",
        "selection": {"mode": "MARKET_DAILY", "sessions": {d: {"ready": [CODE]} for d in DAYS}},
        "development": {
            "start": SCOPE[0],
            "end": SCOPE[1],
            "days": 3,
            "curve": [[d] for d in DAYS],
            "decisions": {DAYS[0]: [{CODE: 0.11}, {}], DAYS[1]: [{CODE: weight}, {}]},
        },
        "dailyExecution": {
            "method": "TDX_DAILY_OPEN_TARGET_V2",
            "participation": replay.PARTICIPATION,
            "development": {"capital": 10000, "indexCurve": dict.fromkeys(DAYS, 1)},
        },
    }
    tape = replay.LocalTape(lab, DAYS, {CODE}, SCOPE, NOW)
    segment = replay.cross_managed.replay_frozen(study, "development", tape, replay.Recorder())
    segment["strategy"]["unresolvedActionDays"] = 1
    study["dailyExecution"]["development"] = segment
    return lab, study


@pytest.mark.parametrize("weight,changed", [(0.2, True), (0.11, False)])
def test_new_cash_can_change_a_whole_lot_without_rewriting_archived_targets(tmp_path, weight, changed):
    lab, study = fixture(tmp_path, weight=weight)
    before = deepcopy(study)
    out = replay.evaluate(lab, INFO, study, "development", SCOPE, NOW)
    assert before == study
    strategy = out["summary"]["strategy"]
    assert strategy["income"] == [{"day": DAYS[-1], "code": CODE, "amount": 8.5}]
    assert strategy["fillDays"] == strategy["orderDays"] == ([DAYS[-1]] if changed else [])
    assert strategy["fills"] == [1, 2 if changed else 1]
    assert strategy["delta"] == (103 if changed else 8.5)
    assert strategy["other"] == (94.5 if changed else 0)
    assert out["ledgers"]["strategy"][DAYS[-1]]["holdings"] == {CODE: 200 if changed else 100}
    assert out["summary"]["control"]["delta"] == 0


def test_delayed_dividend_stays_receivable(tmp_path):
    lab, study = fixture(tmp_path, weight=0.11, pay="2026-11-05")
    data = replay.evaluate(lab, INFO, study, "development", SCOPE, NOW)
    closing = data["ledgers"]["strategy"][DAYS[-1]]
    assert closing["receivable"] == 8.5 and closing["cash"] == 8994.5
    assert data["summary"]["strategy"]["delta"] == 8.5


@pytest.mark.parametrize("issue", ["missing", "wrongPrice", "noTerms", "notPending", "source"])
def test_replay_requires_raw_packages_confirmed_terms_and_identical_control(tmp_path, issue):
    lab, study = fixture(tmp_path)
    segment = study["dailyExecution"]["development"]
    if issue == "missing":
        (tmp_path / "paper-cross-daily-packages" / "20261102.zip").unlink()
    if issue == "wrongPrice":
        segment["orders"][0]["price"] += 0.01
    if issue == "noTerms":
        next((tmp_path / "strategy-trials" / "actions").glob("*.json")).unlink()
    if issue == "notPending":
        segment["strategy"]["unresolvedActionDays"] = 0
    if issue == "source":
        study["dailyExecution"]["participation"] = 0.5
    with pytest.raises(ValueError):
        replay.evaluate(lab, INFO, study, "development", SCOPE, NOW)
    assert not (tmp_path / replay.PROTOCOL).exists()


def test_immutable_artifact_retried_or_tampered(tmp_path):
    path = tmp_path / "output.json"
    key = {"job": 42}
    expected = archive.publish(path, key, NOW, {"net": 0})
    assert archive.publish(path, key, NOW + timedelta(hours=1), {"net": 0}) == expected
    with pytest.raises(ValueError, match="重复"):
        archive.publish(path, key, NOW, {"net": 1})
    path.write_text(json.dumps({**expected, "result": {"net": 2}}))
    with pytest.raises(ValueError, match="校验"):
        archive.read(path, key)
    assert list(tmp_path.iterdir()) == [path]


def test_report_shows_separate_result_without_admitting_or_writing_original(tmp_path):
    env, study = fixture(tmp_path)
    lab = PaperLab(env.path, lambda: None, index_store=env.index_store)
    req = {
        "crossSection": True,
        "researchStart": SCOPE[0],
        "researchDate": SCOPE[1],
        "capital": 10000,
        "direction": {"pool": "MARKET_DAILY"},
        "portfolioAware": True,
    }
    job = lab.jobs.submit(req, "cash-case")["jobId"]
    with lab.db() as db:
        db.execute("UPDATE paper_job SET state='DONE' WHERE id=?", (job,))
        cross_job.save(db, job, {"studies": {"QUALITY": study}})

    def original():
        with lab.db() as db:
            return tuple(
                db.execute(
                    "SELECT request,result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job"
                ).fetchone()
            )

    before = original()
    query = StudyQuery(
        mode="alphaDecay", version=1, researchJob=job, researchFamily="QUALITY", trialSource="daily"
    )
    assert "cashReplay" not in cross_decay_report.report(lab, query)["development"]
    assert replay.register(lab, job, "development") == replay.register(lab, job, "development")
    data = cross_decay_report.report(lab, query)
    assert data["development"]["cashReplay"]["strategy"]["fillDays"] == [DAYS[-1]]
    assert "reason" in data["development"] and "delta" not in data["comparison"]
    assert before == original()
    with lab.db() as db:
        db.execute("UPDATE paper_job SET request=json_set(request,'$.personalStudy',1)")
    with pytest.raises(ValueError):
        replay.register(lab, job, "development")
