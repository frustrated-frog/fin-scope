from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.long_horizon import archive, desk, earnings_archive, earnings_evidence as ev
from finscope_market_data.long_horizon import earnings_public as public, earnings_signals as model
from finscope_market_data.long_horizon import income_protocol as spec, replay, results, style_funds
from finscope_market_data.paper.lab import PaperLab
from test_long_horizon_quality_study import prepare


def test_dedicated_read_has_no_commands_and_needs_same_benchmark_and_style_funds(tmp_path, monkeypatch):
    lab = PaperLab(tmp_path / "paper.db", None)
    app = FastAPI()
    app.include_router(lab.routes())
    route = "/v1/paper/versions/desk-studies"
    request = dict(mode="longHorizonEarnings", version=1)
    with TestClient(app) as client:
        assert client.post(route, json=request).json()["status"] == "NOT_RUN"
        assert not (tmp_path / archive.FOLDER).exists()
        for extra in (dict(version=2), dict(date="2026-12-25"), dict(accountIds=[]), dict(capital=10000)):
            assert client.post(route, json=dict(request, **extra)).status_code == 422
        monkeypatch.setattr(public, "available", lambda *_: True)
        monkeypatch.setattr(results, "read", lambda *_: dict(digest="origin"))
        monkeypatch.setattr(style_funds, "read", lambda *_: dict(digest="styles"))
        monkeypatch.setattr(public, "read", lambda root, funds: dict(digest="summary"))
        assert client.post(route, json=request).json() == dict(status="READY", through="2026-12-25",
                                                               baseline="origin", styles="styles",
                                                               earningsBreadth=dict(digest="summary"))
        monkeypatch.setattr(style_funds, "read", lambda *_: None)
        assert client.post(route, json=request).status_code == 422


def test_invalid_optional_artifact_isolated_and_offline_mode_never_defers(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    db = tmp_path / "paper.db"
    assert "earningsBreadth" not in desk.report(db)
    location = earnings_archive.folder(tmp_path) / "summary.json"
    location.parent.mkdir(parents=True)
    location.symlink_to(tmp_path / "missing")
    report = desk.report(db, inline_income=False)
    assert report["earningsBreadthError"] and report["cashStarts"] and "earningsError" not in report
    monkeypatch.setattr(public, "available", lambda *_: True)
    monkeypatch.setattr(public, "read", lambda *_: dict(advance=False))
    loaded = desk.report(db)
    assert loaded["earningsBreadth"] == {"advance": False} and "earningsBreadthDeferred" not in loaded
    deferred = desk.report(db, inline_income=False)
    assert deferred["earningsBreadthDeferred"] and "earningsBreadth" not in deferred
    assert "earningsBreadth" not in desk.report(db, prior=True)


def test_one_joint_family_and_missing_test_keeps_its_slot_and_no_stub_month():
    parts = {}
    for name in model.SPANS:
        n = spec.SPANS[name][3]
        months = [dict(complete=True, nets=dict.fromkeys((model.PRIMARY, *ev.PEERS), .01)) for _ in range(n)]
        months.append(dict(complete=False, nets={model.PRIMARY: 10.}))
        tests = {key: dict(months=n, mean=0., lower=0., upper=0., p=None, iterations=10000, block=3)
                 for key in ev.PEERS}
        parts[name] = dict(months=months, tests=tests)
    parts["latest"]["tests"]["BALANCED"]["p"] = .001
    parts["middle"]["tests"]["ACCEL"]["p"] = .002
    ev.adjust(parts)
    assert parts["latest"]["tests"]["BALANCED"]["adjusted"] == .022
    assert parts["middle"]["tests"]["ACCEL"]["adjusted"] == .042
    assert parts["middle"]["tests"]["LAG"]["adjusted"] is None
    with pytest.raises(ValueError, match="两个时期"):
        ev.adjust({"latest": parts["latest"]})
    parts["latest"]["months"][0]["nets"]["DUAL"] = .018
    with pytest.raises(ValueError, match="均值"):
        ev.adjust(parts)
    del parts["middle"]["tests"]["FRESH"]
    with pytest.raises(ValueError, match="预定"):
        ev.adjust(parts)


def test_summary_rejects_inconsistent_proof_and_verifying_does_not_rerun_bootstrap(tmp_path, monkeypatch):
    directory = earnings_archive.folder(tmp_path)
    key = {"version": "test"}
    summary = dict(parts={"middle": dict(tests={}, gates={"coverage": False})})
    record = public.proof(summary)
    public.store.finish(directory / "summary.json", key, record, False)
    monkeypatch.setattr(public, "load", lambda *_: (key,))

    def reproduce(_, tests):
        assert tests == {"middle": {}}
        return summary

    monkeypatch.setattr(public, "derive", reproduce)
    assert public.read(tmp_path)["parts"] == summary["parts"]
    summary["parts"]["middle"]["gates"]["coverage"] = True
    with pytest.raises(ValueError, match="归档不一致"):
        public.read(tmp_path)


def success():
    full = {k: {c: dict(net=.20 if k in ("DUAL", "LAG", "FRESH") else .15, drawdown=-.1)
                for c in replay.CASES} for k in model.RULES}
    annual = {m: dict(count=22, wins=dict.fromkeys((model.BASE, *ev.FUNDS), 12)) for m in ev.MODES}
    return dict(full=full, annual=annual, references={k: dict(net=.19) for k in ev.FUNDS},
                risk=dict(DUAL=dict(pending=0)), months=[dict(common=100, count=200)],
                tests=dict(BALANCED=dict(adjusted=.049, mean=.0001)))


@pytest.mark.parametrize("gate,path,value", [
    ("base", ("full", "DUAL", "base", "net"), .19),
    ("delay", ("full", "BALANCED", "delay", "net"), .20),
    ("friction", ("full", "BALANCED", "friction", "net"), .21),
    ("drawdown", ("full", "DUAL", "base", "drawdown"), -.101),
    ("cash", ("annual", "cash", "wins", "BALANCED"), 11),
    ("carry", ("annual", "carry", "wins", "512890"), 11),
    ("both", ("full", "PEERS", "base", "net"), .2),
    ("lag", ("full", "LAG", "base", "net"), .15),
    ("fresh", ("full", "FRESH", "base", "net"), .14),
    ("coverage", ("months", 0, "common"), 99),
    ("coverage", ("months", 0, "count"), 201),
    ("clear", ("risk", "DUAL", "pending"), 1),
    ("significant", ("tests", "BALANCED", "adjusted"), None),
    ("significant", ("tests", "BALANCED", "adjusted"), .05),
    ("significant", ("tests", "BALANCED", "mean"), 0.),
])
def test_independent_gates_cannot_be_rescued_by_a_winning_control(gate, path, value):
    part = success()
    assert all(ev.gates(part).values())
    target = part
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value
    part["full"]["PLUS"]["base"]["net"] = 10.
    assert not ev.gates(part)[gate]


def test_cash_and_carry_calculation_excludes_short_month_and_recomputes_threshold():
    windows = [dict(start="2020-01-02", end="2020-12-31", references=dict.fromkeys(ev.REFS, 0.))]
    months = [dict(start="2020-01-02", end="2020-12-31", complete=True,
                   nets=dict.fromkeys((*model.RULES, *ev.REFS), 0.)) for _ in range(12)]
    months.append(dict(complete=False, nets={}))
    carry = {c: {k: dict(net=[0.], drawdown=[0.], flagged=[0]) for k in model.RULES} for c in replay.CASES}
    accounts = {k: {c: dict(net=0., drawdown=0., pending=0) for c in replay.CASES} for k in model.RULES}
    source, data = dict(launches=[{}, *windows]), dict(trials=[{}, dict(accounts=accounts)])
    ranges, paths = ev.windows(source, data, carry, months)
    group = deepcopy(paths["base"]["cash"])
    group["DUAL"]["net"] = [.50]
    assert ev.annual(ranges, group)["goals"] == 1
    assert ev.annual(ranges, paths["base"]["carry"])["goals"] == 0
    months[1]["nets"]["PEERS"] = .001
    with pytest.raises(ValueError, match="还原"):
        ev.windows(source, data, carry, months)
