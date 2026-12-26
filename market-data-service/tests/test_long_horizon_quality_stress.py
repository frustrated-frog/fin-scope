from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import desk, quality_attribution, quality_exclusions, quality_followup
from finscope_market_data.long_horizon import quality_stress, quality_study, signals, starts
from test_long_horizon_quality_scores import DAY, PERIODS, example
from test_long_horizon_quality_study import prepare


def test_both_sides_exclude_before_rank_buffer_and_use_the_next_name_with_the_same_original_scores():
    n = 45
    codes = np.array([str(600000 + i) for i in range(n)])
    frame = signals.Sample(codes, np.ones(n), np.zeros((60, n)), np.zeros((21, n)), np.ones(n))
    ranks = np.linspace(1, 0, n)
    banned = {codes[0], codes[20], codes[39]}
    pool, scores = quality_exclusions.remove(frame, ranks, banned)
    assert pool.returns.shape == (60, n - 3) and pool.amounts.shape == (21, n - 3)
    assert scores.tolist() == [rank for code, rank in zip(codes, ranks, strict=True) if code not in banned]
    picks = signals.ranks(pool, scores, {*banned, codes[42]})
    assert picks == [codes[42], *codes[1:20]]
    assert frame.codes[0] == codes[0] and len(frame.codes) == n


def test_lifting_estimate_requirement_keeps_scope_and_date_filters():
    codes = ["600519", "000002", "000003", "000004", "300001", "688001"]
    source = example(codes)
    for code in codes[1:]:
        source["cash", PERIODS[0]][code][-1] = 0
    source["income", PERIODS[1]]["000003"][1] = DAY
    source["income", PERIODS[2]]["000004"][2] = "银行"
    source["income", PERIODS[-1]]["300001"][-1] = None
    allowed, veto = quality_exclusions.without_estimates(codes, {"688001"}, DAY, source)
    assert allowed == {"600519", "000002"}
    assert veto == {"000002"}


def test_paired_pressure_replays_every_book_and_does_not_hide_parent_on_error(tmp_path, monkeypatch):
    baseline, _, tape = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(quality_study.cash_notices, "corrected", lambda t, *args: t)
    original = quality_study.results.read

    def primary(*args, **kwargs):
        info = original(*args, **kwargs)
        info["study"]["coverage"] = dict(inputDigest=quality_stress.sealed.digest(tape.sources))
        return info

    monkeypatch.setattr(quality_study.results, "read", primary)
    with pytest.raises(ValueError, match="特别分红"):
        quality_stress.run(tmp_path)
    quality_study.run(tmp_path)
    revised = quality_study.run(tmp_path, revised=True)
    extra = quality_followup.run(tmp_path)
    with pytest.raises(ValueError, match="逐股归因"):
        quality_stress.run(tmp_path)
    monkeypatch.setattr(quality_attribution, "attach_names", lambda *_: None)
    attribution = quality_attribution.run(tmp_path)
    with pytest.raises(ValueError, match="已登记"):
        quality_stress.identity(attribution)
    _, books = starts.launch(tape, starts.frames(tape), {c: i for i, c in enumerate(tape.codes)},
                             tape.days.index("2021-12-31"), len(tape.days) - 1)
    first = books["EP_ONLY"]["base"]["selections"][0]["targets"]
    monkeypatch.setitem(quality_exclusions.LISTS, "positive", tuple(first[:3]))
    monkeypatch.setitem(quality_exclusions.LISTS, "negative", tuple(first[3:6]))
    for side, codes in quality_exclusions.LISTS.items():
        attribution["rows"]["CASH_VETO"][side] = [dict(code=c) for c in codes]
    monkeypatch.setattr(quality_attribution, "read", lambda *_: attribution)
    with pytest.raises(ValueError, match="尚未登记"):
        quality_stress.run(tmp_path, check_only=True)
    report = quality_stress.run(tmp_path)
    assert report["checks"]["accounts"] == 75
    assert report["changed"]["POS_CASH"] >= 3 and report["changed"]["NEG_EP"] >= 3
    assert report["more"] == report["changed"]["STATEMENTS"] == 0
    assert report["summary"]["positive"]["base"]["wins"] == 0
    assert report["launches"][0]["accounts"]["STATEMENTS"] == extra["launches"][0]["accounts"]["CASH_VETO"]
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    assert quality_stress.run(tmp_path, check_only=True) == report
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    visible = desk.report(tmp_path / "test.db")["qualityGrowth"]
    assert visible["cashStress"] == report
    saved = quality_stress.sealed.read(quality_stress.folder(tmp_path) / "report.json", quality_stress.identity(attribution))
    shifted = deepcopy(saved["result"]["launches"])
    shifted[-1]["end"] = shifted[-1]["start"]
    with pytest.raises(ValueError, match="日期"):
        quality_stress.summarize(shifted, baseline)
    ledger = quality_stress.folder(tmp_path) / (report["launches"][0]["proof"] + ".json.gz")
    ledger.write_bytes(b"bad")
    with pytest.raises(ValueError, match="账本摘要"):
        quality_stress.read(tmp_path, baseline, revised, attribution)
    visible = desk.report(tmp_path / "test.db")["qualityGrowth"]
    assert "cashStress" not in visible and "diagnosticError" in visible and visible["attribution"] == attribution
