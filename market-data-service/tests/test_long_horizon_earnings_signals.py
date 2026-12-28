from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import archive, earnings_industries as sectors, earnings_inputs as inputs
from finscope_market_data.long_horizon import earnings_signals as model, quality_scores, signals


def test_industry_dates_respect_later_modifications_and_ignore_future_changes():
    assert sectors.as_of("2019-07-08").cutoff == "2018-06-11"
    assert sectors.as_of("2019-07-09").cutoff == "2019-07-08"
    assert sectors.as_of("2020-06-12").cutoff == "2019-07-08"
    assert sectors.as_of("2022-12-27").cutoff == "2021-06-15"
    assert sectors.as_of("2022-12-28").cutoff == "2022-12-27"
    with pytest.raises(ValueError, match="没有早于"):
        sectors.as_of("2018-06-11")
    assert not inputs.expired("2024-06-27", "2022-12-27")
    assert inputs.expired("2024-06-28", "2022-12-27")


def test_two_sheet_layouts_preserve_leading_zeroes_and_skip_hk_b_shares():
    header = ("A股代码", "上市公司名称", "二级行业编码")
    entry = ("000001", "银行", "C0701")
    rows = [header, entry, (None, "B", "C0701"), ("00001", "H", "C0701"), ("900901", "B", "C0701")]
    assert sectors.members(iter([("日期",), *rows]), 1) == {"000001": "C0701"}
    assert sectors.members(iter([("证券代码", *header[1:]), entry]), 1) == {"000001": "C0701"}
    for invalid in [entry, ("600001", "", None), (600001, "", "C0701")]:
        with pytest.raises(ValueError, match="重复或行业"):
            sectors.members(iter([*rows, invalid]), 2)
    with pytest.raises(ValueError, match="数量"):
        sectors.members(iter(rows), 2)


def test_import_is_pinned_idempotent_and_never_silently_accepts_another_edition(tmp_path, monkeypatch):
    edition = replace(sectors.EDITIONS[0], count=1, digest=archive.fingerprint(b"fixture"))
    monkeypatch.setattr(sectors, "EDITIONS", (edition,))
    monkeypatch.setattr(sectors, "parse", lambda *_: {"000001": "C0701"})
    path = tmp_path / edition.filename
    path.write_bytes(b"fixture")
    first = sectors.prepare(tmp_path, tmp_path)
    assert sectors.prepare(tmp_path, tmp_path) == sectors.prepare(tmp_path) == first
    path.write_bytes(b"another")
    with pytest.raises(ValueError, match="禁止替换"):
        sectors.prepare(tmp_path, tmp_path)
    assert sectors.prepare(tmp_path) == first
    monkeypatch.setattr(sectors, "parse", lambda *_: {"000001": "C0101"})
    with pytest.raises(ValueError, match="代码映射"):
        sectors.prepare(tmp_path)
    (sectors.folder(tmp_path) / edition.filename).write_bytes(b"changed")
    with pytest.raises(ValueError, match="禁止替换"):
        sectors.load(tmp_path)


def test_ratios_keep_losses_and_suppress_very_small_changes_and_incomplete_rows():
    codes = list("abcd")
    data = [dict(a=[20, 2, -2], b=[10, 1, 5], d=[10, 0, 2]),
            dict(a=[10, 1, -2], b=[10, 1, 5], d=[20, 2, 2]),
            dict(a=[100, 2, 20], b=[10, 1, 5.001], c=[20, 1, 4], d=[20, 2, 2])]
    growth, accel = model.earnings(codes, data)
    assert growth[:2] == pytest.approx([-.1, 0])
    assert accel[:2] == pytest.approx([.1, 0])
    assert np.isnan(growth[2:]).all() and np.isnan(accel[2:]).all()


def test_breadth_excludes_self_from_votes_and_from_both_coverage_counts():
    codes = list(range(23))
    industry = dict.fromkeys(codes, "A")
    values = np.array([-1., *([1.] * 8), -1, 0, *([np.nan] * 12)])
    assert np.isnan(model.breadth(codes, values, industry)[0])
    del industry[22], industry[21]
    assert model.breadth(codes, values, industry)[0] == .85
    assert np.isnan(model.breadth(codes, values, industry)[21])
    values[0] = np.nan
    assert model.breadth(codes, values, industry)[0] == .85
    assert np.isnan(model.breadth(codes, values, industry)[1])
    values[0] = 1.
    assert model.breadth(codes, values, industry)[0] == .85
    with pytest.raises(ValueError, match="重复"):
        model.breadth([1, 1], [1, 1], industry)


def example(n=16):
    codes = np.array([str(i) for i in range(n)])
    rng = np.random.default_rng(31)
    frame = signals.Sample(codes, np.ones(n), rng.normal(size=(60, n)), np.ones((21, n)), np.ones(n))
    day = "2025-01-31"
    stamps = [f"2024-{i:02d}-30" for i in range(4, 13)] + [day]
    data = inputs.Inputs(stamps, {d: {code: [15, 1, rng.uniform(1, 15)] for code in codes} for d in stamps},
                         {"2022-12-27": dict.fromkeys(codes, "A")})
    sample = quality_scores.Section(frame, {}, {"BALANCED": rng.random(n)}, frozenset(),
                                    dict(day=day, scoreDigest="inputs"))
    return sample, data


def test_turnover_uses_four_blocks_and_counts_flats_only_in_denominator():
    item, _ = example(1)
    frame = item.frame
    frame.amounts[0, 0] = 500
    frame.returns[-20:, 0] = [-1] * 5 + [1] * 5 + [1, 1, 1, 0, 0] + [1, 0, 0, 0, 0]
    frame.amounts[-5, 0] = 4
    assert model.persistence(frame)[0] == pytest.approx(.55)
    frame.amounts[-1, 0] = 0
    with pytest.raises(ValueError, match="成交"):
        model.persistence(frame)


def test_delayed_grid_stale_neutralization_no_mutation_or_future_leakage():
    old, data = example()
    day = old.audit["day"]
    first = model.section(old, data)
    assert list(first.scores) == list(model.RULES)
    assert first.audit["current"]["dates"] == ["2024-12-30", "2024-09-30", "2024-06-30"]
    assert first.audit["delayed"]["dates"] == ["2024-11-30", "2024-08-30", "2024-05-30"]
    assert first.audit["stale"] and np.array_equal(first.scores["FRESH"], first.scores["ACCEL"])
    assert first.scores["BALANCED"] is old.scores["BALANCED"]
    assert len(old.scores) == 1
    data.ratios[day].clear()
    assert model.section(old, data.through(day)).audit == first.audit
    data.ratios["2024-12-30"].clear()
    changed = model.section(old, data)
    assert changed.audit["current"]["common"] == 0
    assert np.array_equal(changed.scores["LAG"], first.scores["LAG"])
    assert np.allclose(changed.scores["DUAL"], 2 * old.scores["BALANCED"] + 1)
    with pytest.raises(ValueError, match="预热"):
        inputs.required(data.dates, data.dates[3], 0)
    with pytest.raises(ValueError, match="时点"):
        inputs.required(data.dates, day, -1)
    data.dates.pop(-2)
    with pytest.raises(ValueError, match="错位"):
        inputs.required(data.dates, day, 0)


def test_seasonal_gap_and_unavailable_first_day_are_not_substituted():
    with pytest.raises(ValueError, match="月末日期"):
        inputs.dates({"parts": {"latest": {"signals": []}}})
    stamps = [f"2022-{i:02d}-28" for i in range(1, 13)]
    assert inputs.required(stamps, stamps[-1], 0)[1].cutoff == "2022-12-27"
    assert inputs.required(stamps, stamps[-1], 1)[1].cutoff == "2021-06-15"
