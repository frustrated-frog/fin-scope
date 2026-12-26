from copy import deepcopy
from datetime import datetime
import gzip

import pytest

from finscope_market_data.long_horizon import archive, desk, earnings_check, forward, market, notice_review
from finscope_market_data.long_horizon import protocol, quality_archive, quality_inputs, quality_study
from finscope_market_data.long_horizon import results, starts, statistics, style_funds
from finscope_market_data.paper import cross_experiment_archive as sealed
from test_long_horizon_verify import quotes


def prepare(tmp_path, monkeypatch):
    tape = quotes()
    monkeypatch.setattr(protocol, "dates", lambda: list(tape.days))
    offset = tape.days.index(protocol.FIRST_SIGNAL)
    dates = list(tape.days[offset:])
    points = statistics.month_points(dates[1:])
    windows = [("full", 0, len(dates)-1), ("holdout", points[1], len(dates)-1), ("year", 0, points[-1])]
    monkeypatch.setattr(starts, "launches", lambda _: windows)
    paths = {k: [1.] * len(dates) for k in ["000300", "510300", "510880", "512890"]}
    original = dict(study=dict(dates=dates, index=paths["000300"], passive=paths["510300"]))
    reviewed = dict(study=dict(coverage=dict(inputDigest=sealed.digest(tape.sources))))
    monkeypatch.setattr(results, "read", lambda *_, **kw: reviewed if kw.get("reviewed") else dict(original))
    monkeypatch.setattr(notice_review, "public", lambda *_: {"digest": "reviewed"})
    monkeypatch.setattr(style_funds, "read", lambda *_a, **_k: dict(curves={k: v for k, v in paths.items()
                                                                             if k in ("510880", "512890")}))
    monkeypatch.setattr(market, "load", lambda *_: tape)
    monkeypatch.setattr(quality_study.cash_notices, "corrected", lambda t: t)
    base = dict(launches=[], digest="test")
    columns = {c: i for i, c in enumerate(tape.codes)}
    for kind, a, b in windows:
        metrics, evidence = starts.launch(tape, starts.frames(tape), columns, offset+a, offset+b)
        data = gzip.compress(archive.canonical(evidence), mtime=0)
        proof = archive.fingerprint(data)
        archive.publish(starts.folder(tmp_path, protocol.END) / (proof + ".json.gz"), data)
        base["launches"].append(dict(kind=kind, start=dates[a+1], signal=dates[a], end=dates[b], days=b-a,
                                     accounts=metrics, references=dict.fromkeys(paths, 0.), proof=proof))
    monkeypatch.setattr(starts, "read", lambda *_a, **_k: base)
    monkeypatch.setattr(earnings_check, "read", lambda *_: None)
    monkeypatch.setattr(forward, "report", lambda *_: dict(digest="prior"))
    for kind, day in quality_inputs.needed(tape.days):
        rows = {}
        for i, code in enumerate(tape.codes):
            prefix = ["2021-10-01", "2021-10-31", "通用"]
            rows[code] = {"income": [*prefix, 120., i], "cash": [*prefix, 55.],
                          "ratios": [100., 3., 1 + i, -5.]}[kind]
        path = quality_inputs.location(tmp_path, kind, day)
        sealed.publish(path, dict(version=quality_inputs.VERSION, kind=kind, day=day), datetime.now(archive.ZONE), rows)
    return base, dates, tape


def test_full_pipeline_and_replay_are_reproducible_and_input_damage_is_isolated(tmp_path, monkeypatch):
    baseline, dates, tape = prepare(tmp_path, monkeypatch)
    assert quality_archive.read(tmp_path, baseline, dates) is None
    with pytest.raises(ValueError, match="只读"):
        quality_study.run(tmp_path, align_ratios=True)
    with pytest.raises(ValueError, match="没有已封存"):
        quality_study.run(tmp_path, check_only=True)
    report = quality_study.run(tmp_path)
    assert report["checks"]["accounts"] == 75
    assert report["summary"]["coverage"]["matched"] == 540
    assert report["comparison"]["months"] == 2
    assert len(report["comparison"]["tests"]) == 12
    desk_path = tmp_path / "paper-trading.db"
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    assert quality_study.run(tmp_path, check_only=True) == report
    assert desk.report(desk_path)["qualityGrowth"] == report
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    with pytest.raises(ValueError, match="不符"):
        quality_archive.read(tmp_path, dict(baseline, digest="changed"), dates)
    first_source = quality_inputs.needed(tape.days)[0]
    path = quality_inputs.location(tmp_path, *first_source)
    original = path.read_bytes()
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="变化"):
        quality_archive.read(tmp_path, baseline, dates)
    visible = desk.report(desk_path)
    assert "qualityError" in visible and "qualityGrowth" not in visible
    assert visible["forward"]["digest"] == "prior" and visible["cashStarts"] == baseline
    path.write_bytes(original)
    first = report["launches"][0]
    proof = quality_archive.folder(tmp_path) / (first["proof"] + ".json.gz")
    proof.write_bytes(b"broken")
    with pytest.raises(ValueError, match="账本摘要"):
        quality_archive.read(tmp_path, baseline, dates)


def test_identity_dates_controls_and_summary_are_verified_before_display(tmp_path, monkeypatch):
    baseline, dates, tape = prepare(tmp_path, monkeypatch)
    report = quality_study.run(tmp_path)
    changed = deepcopy(report)
    changed["curves"]["REPORT"][-1] += 100
    with pytest.raises(ValueError, match="净值"):
        quality_archive.check_curves(changed, dates, baseline)
    with pytest.raises(ValueError, match="核对数量"):
        quality_archive.check_rows(tmp_path, report["launches"], dict(report["checks"], accounts=0))
    with pytest.raises(ValueError, match="不一致"):
        quality_study.align(tape, dates, baseline, {"512890": [1.] * (len(dates)-1) + [2.]})
    with pytest.raises(ValueError, match="起点"):
        baseline["launches"][1]["start"] = dates[0]
        quality_study.align(tape, dates, baseline, {})
    with pytest.raises(ValueError, match="标识"):
        quality_archive.proof_bytes(tmp_path, "../other")
    with pytest.raises(ValueError, match="不一致"):
        quality_archive.finish(tmp_path, baseline, dates, changed, check_only=True)
