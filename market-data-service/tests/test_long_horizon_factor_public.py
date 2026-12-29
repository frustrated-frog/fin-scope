import json
import os

from fastapi import FastAPI
from fastapi.testclient import TestClient

from finscope_market_data.long_horizon import archive, factor_public as public, protocol
from finscope_market_data.paper.lab import PaperLab

ROUTE = "/v1/paper/versions/desk-studies"
QUERY = dict(mode="longHorizonFactors", version=1)


def install(root, monkeypatch, version="durable-value-v1"):
    path = root / archive.FOLDER / version / "summary.json"
    path.parent.mkdir(parents=True)
    result = dict(primary="DURABLE", parts={"latest": dict(months=[{}], years=[{"net": .1}])})
    item = dict(identity=dict(version=version), result=result)
    digest = public.sealed.digest(item)
    path.write_text(json.dumps(dict(item, digest=digest)))
    monkeypatch.setitem(public.STUDIES, version, ("持续盈利", digest))
    return path


def test_only_sealed_summaries_no_commands_or_creation(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(PaperLab(tmp_path / "paper.db", None).routes())
    with TestClient(app) as client:
        assert client.post(ROUTE, json=QUERY).json() == dict(status="NOT_RUN", through=str(protocol.END))
        assert not (tmp_path / archive.FOLDER).exists()
        for change in (dict(version=2), dict(action="SWITCH"), dict(date="2026-12-25"), dict(capital=10000)):
            assert client.post(ROUTE, json=dict(QUERY, **change)).status_code == 422
        install(tmp_path, monkeypatch)
        assert client.post(ROUTE, json=QUERY).status_code == 422
        original = dict(digest=public.BASELINE)
        styles = dict(digest="old")
        monkeypatch.setattr(public.results, "read", lambda root: original)
        monkeypatch.setattr(public.style_funds, "read", lambda root, end, record: styles)
        assert client.post(ROUTE, json=QUERY).status_code == 422
        styles["digest"] = public.STYLES
        result = client.post(ROUTE, json=QUERY).json()
        assert result["status"] == "READY" and result["through"] == str(protocol.END)
        assert (result["baseline"], result["styles"]) == (public.BASELINE, public.STYLES)
        assert result["factorStudies"]["studies"][0]["parts"]["latest"] == {"years": [{"net": .1}]}
        original["digest"] = "replaced"
        assert client.post(ROUTE, json=QUERY).status_code == 422
        monkeypatch.setattr(public.results, "read", lambda root: {}["missing"])
        assert client.post(ROUTE, json=QUERY).status_code == 422


def test_online_defers_without_opening_evidence_and_offline_binds_both_parents(tmp_path, monkeypatch):
    install(tmp_path, monkeypatch)
    record = dict(digest=public.BASELINE, styleFunds=dict(digest=public.STYLES))
    with monkeypatch.context() as scope:
        scope.setattr(public, "payload", lambda root: 1 / 0)
        online = record.copy()
        public.attach(tmp_path, online, False)
        assert online == dict(record, factorDeferred=True)
    for wrong in (dict(record, digest="other"), dict(record, styleFunds={})):
        public.attach(tmp_path, wrong, True)
        assert "factorStudies" not in wrong and "factorError" in wrong
    public.attach(tmp_path, record, True)
    assert record["factorStudies"] == json.loads(public.payload(tmp_path))["factorStudies"]


def test_same_length_and_timestamp_replacement_cannot_hit_cache_or_hide_other_results(tmp_path, monkeypatch):
    path = install(tmp_path, monkeypatch)
    install(tmp_path, monkeypatch, "other")
    original = public.payload(tmp_path)
    assert public.payload(tmp_path) is original
    stamp = path.stat()
    path.write_bytes(path.read_bytes().replace(b"0.1", b"0.9"))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    data = json.loads(public.payload(tmp_path))["factorStudies"]
    assert len(data["studies"]) == len(data["errors"]) == 1
    assert "持续盈利" in data["errors"][0] and str(tmp_path) not in data["errors"][0]
    path.unlink()
    assert not json.loads(public.payload(tmp_path))["factorStudies"]["errors"]


def test_linked_experiment_is_never_opened(tmp_path, monkeypatch):
    path = install(tmp_path, monkeypatch)
    moved = tmp_path / "other"
    path.parent.rename(moved)
    path.parent.symlink_to(moved, target_is_directory=True)
    result = json.loads(public.payload(tmp_path))["factorStudies"]
    assert result["errors"] and not result["studies"]


def test_large_invalid_or_resealed_study_never_leaves_a_stale_result(tmp_path, monkeypatch):
    path = install(tmp_path, monkeypatch)
    item = json.loads(path.read_bytes())
    item["result"]["passed"] = True
    del item["digest"]
    for raw in (b"z" * (public.LIMIT + 1), b"", b"[]", json.dumps(dict(item, digest=public.sealed.digest(item))).encode()):
        path.write_bytes(raw)
        data = json.loads(public.payload(tmp_path))["factorStudies"]
        assert data["errors"] and not data["studies"]


def test_continuous_needs_its_own_seal_and_a_valid_matching_experiment(tmp_path, monkeypatch):
    version = "overnight-carry-v1"
    path = tmp_path / archive.FOLDER / version / "summary.json"
    path.parent.mkdir(parents=True)
    item = dict(identity=dict(version=version), result=dict(days=3375))
    digest = public.sealed.digest(item)
    path.write_text(json.dumps(dict(item, digest=digest)))
    monkeypatch.setattr(public, "CARRY", digest)
    assert json.loads(public.payload(tmp_path))["status"] == "NOT_RUN"
    install(tmp_path, monkeypatch)
    parent = install(tmp_path, monkeypatch, public.BUDGET)
    before = public.payload(tmp_path)
    budget, other = json.loads(before)["factorStudies"]["studies"]
    assert budget["continuous"] == dict(version=version, days=3375, digest=digest)
    assert "continuous" not in other
    stamp = path.stat()
    path.write_bytes(path.read_bytes().replace(b"3375", b"3376"))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    damaged = json.loads(public.payload(tmp_path))["factorStudies"]
    assert len(damaged["errors"]) == 1 and len(damaged["studies"]) == 2
    assert "continuous" not in damaged["studies"][0]
    path.write_text(json.dumps(dict(item, digest=digest)))
    parent.write_text("{}")
    damaged = json.loads(public.payload(tmp_path))["factorStudies"]
    assert damaged["studies"] == [other] and len(damaged["errors"]) == 1


def test_payment_summary_requires_the_unmodified_original_and_only_fails_locally(tmp_path, monkeypatch):
    install(tmp_path, monkeypatch, public.BUDGET)
    folder = tmp_path / archive.FOLDER

    def add(version, key):
        path = folder / version / "summary.json"
        path.parent.mkdir()
        item = dict(identity=dict(version=version), result=dict(days=3375))
        digest = public.sealed.digest(item)
        path.write_text(json.dumps(dict(item, digest=digest)))
        monkeypatch.setattr(public, key, digest)
        return path

    def data():
        return json.loads(public.payload(tmp_path))["factorStudies"]

    pay = add("overnight-payments-v1", "REINVESTED")
    assert "reinvested" not in data()["studies"][0]
    base = add("overnight-carry-v1", "CARRY")
    assert data()["studies"][0]["reinvested"]["days"] == 3375
    raw = pay.read_bytes()
    pay.write_bytes(raw.replace(b"3375", b"3374"))
    assert "reinvested" not in data()["studies"][0] and data()["studies"][0]["continuous"]["days"] == 3375
    assert "再投资" in data()["errors"][0]
    pay.write_bytes(raw)
    base.write_text("null")
    assert "reinvested" not in data()["studies"][0] and "一次入金" in data()["errors"][0]


def test_year_review_only_attaches_to_matching_books_and_disables_alone_on_change(tmp_path, monkeypatch):
    install(tmp_path, monkeypatch, public.BUDGET)

    def publish(version, key, identity, result):
        path = tmp_path / archive.FOLDER / version / "summary.json"
        path.parent.mkdir(exist_ok=True)
        item = dict(identity=identity, result=result)
        digest = public.sealed.digest(item)
        path.write_text(json.dumps(dict(item, digest=digest)))
        monkeypatch.setattr(public, key, digest)
        return path

    def data():
        return json.loads(public.payload(tmp_path))["factorStudies"]

    publish("overnight-carry-v1", "CARRY", dict(study="old"), dict(days=3375))
    publish("overnight-payments-v1", "REINVESTED", dict(study="paid"), dict(days=3375))
    scope = dict(continuous="old", reinvested="paid", haircut=.2)
    contents = dict(continuous={"rule": 1}, reinvested={"rule": 2})
    path = publish("carry-review-v1", "REVIEW", scope, contents)
    study = data()["studies"][0]
    assert study["continuous"]["review"]["rules"] == contents["continuous"]
    assert study["reinvested"]["review"]["rules"] == contents["reinvested"]
    path.write_bytes(path.read_bytes().replace(b'"rule": 2', b'"rule": 3'))
    assert "逐年" in data()["errors"][0] and "review" not in data()["studies"][0]["reinvested"]
    for change in [dict(haircut=.3), dict(continuous="paid"), dict(reinvested="old")]:
        publish("carry-review-v1", "REVIEW", dict(scope, **change), contents)
        study = data()["studies"][0]
        for key in contents:
            assert study[key]["days"] == 3375 and "review" not in study[key]
