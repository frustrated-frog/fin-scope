from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import durable as model, earnings_inputs, signals
from finscope_market_data.long_horizon import durable_study as study


def inputs():
    dates = [str(date(2022 + i // 12, 1 + i % 12, 28)) for i in range(16)]
    codes = np.asarray([f"600{i:03d}" for i in range(120)])
    table = {c: (10., 1.) for c in codes}
    data = earnings_inputs.Inputs(dates, {d: table.copy() for d in dates}, {
        "2022-12-27": {c: model.BANK if i == 0 else "C0201" for i, c in enumerate(codes[:-1])}
    })
    return codes, data, dates[14]


def test_quarterly_quality_is_second_lowest_not_peak_and_value_uses_only_last_lagged_pe():
    codes, data, day = inputs()
    for i, pb in zip((1, 4, 7, 10, 13), (.5, 2., 2., 2., 1.), strict=True):
        data.ratios[data.dates[i]][codes[0]] = (5. if i == 13 else 10., pb)
    data.ratios[data.dates[10]][codes[1]] = (1., 100.)
    data.ratios[data.dates[13]][codes[2]] = (0., 1.)
    data.ratios[data.dates[1]].pop(codes[3])
    v, q, valid, audit = model.factors(codes, data, day, 1)
    assert v[0] == q[0] == 1 and q[1] == q[5] < .5 and v[1] == v[5]
    assert audit["dates"] == data.dates[1:14:3] and audit["eligible"] == 118
    assert valid == set(codes) - {codes[2], codes[3]}
    assert model.factors(codes, data, day, 2)[3]["dates"] == data.dates[:13:3]
    for d in data.dates[14:]:
        data.ratios[d].clear()
    assert np.array_equal(q, model.factors(codes, data.through(day), day, 1)[1])


@pytest.mark.parametrize("bad", [0., None, -1., np.nan, np.inf])
def test_weak_coverage_and_nonpositive_or_invalid_valuation_cannot_enter(bad):
    codes, data, day = inputs()
    table = data.ratios[data.dates[4]]
    for c in codes[:21]:
        table[c] = (10., bad)
    with pytest.raises(ValueError, match="合格池"):
        model.factors(codes, data, day, 1)


def test_quarter_grid_rejects_wrong_month_or_short_warmup():
    codes, data, day = inputs()
    with pytest.raises(ValueError, match="五个"):
        model.factors(codes, data, data.dates[12], 1)
    with pytest.raises(ValueError, match="滞后"):
        model.factors(codes, data, day, 0)
    dates = data.dates.copy()
    dates[7] = dates[6]
    with pytest.raises(ValueError, match="错位"):
        model.factors(codes, replace(data, dates=dates), day, 1)


def test_matched_bank_exclusions_and_buffer_do_not_mutate_baseline():
    codes, data, day = inputs()
    frame = SimpleNamespace(codes=codes, returns=np.random.default_rng(42).normal(size=(60, len(codes))))
    base = np.linspace(1., 0., len(codes))
    base[-1] = 1.
    original = SimpleNamespace(frame=frame, scores={model.BASE: base}, audit=dict(day=day, scoreDigest="sample"))
    sample = model.section(original, data)
    held = {str(codes[25])}
    assert set(sample.scores) == set(model.RULES)
    assert sample.choose(model.BASE, held) == signals.ranks(frame, base, held)
    assert sample.choose(model.MAIN, held)[0] == codes[25]
    assert codes[25] not in sample.choose("UNBUFFERED", held)
    for key in ("BASE_NO_BANK", "NO_BANK"):
        targets = sample.choose(key, held)
        assert not {codes[0], codes[-1]}.intersection(targets)
        assert len(targets) == 20
    assert sample.audit == model.section(original, data.through(day)).audit
    assert list(original.scores) == [model.BASE]


def test_sector_audit_excludes_unknown_industry_and_same_name_banks_from_matched_arms():
    codes, data, day = inputs()
    frame = SimpleNamespace(codes=codes, returns=np.random.default_rng(24).normal(size=(60, len(codes))))
    original = SimpleNamespace(frame=frame, scores={model.BASE: np.ones(len(codes))},
                               prices=dict.fromkeys(codes, 10.), audit=dict(day=day, scoreDigest="sample"))
    sample = model.section(original, data)
    books = {k: {"base": {"selections": [dict(day=day, targets=sample.choose(k, {}))]}} for k in model.RULES}
    result = study.exposures(books, {0: sample})
    assert result[model.MAIN][0]["bank"] == 1
    assert result["NO_BANK"][0]["bank"] == result["BASE_NO_BANK"][0]["unknown"] == 0
    books["NO_BANK"]["base"]["selections"][0]["targets"][0] = str(codes[0])
    with pytest.raises(ValueError, match="候选范围"):
        study.exposures(books, {0: sample})


def test_replay_refuses_modified_inputs_before_loading_prices(tmp_path, monkeypatch):
    monkeypatch.setattr(study.store, "parent", lambda root: {})
    monkeypatch.setattr(model, "load", lambda root, parent: (None, "changed"))
    with pytest.raises(ValueError, match="月末估值"):
        study.run(tmp_path)
    assert not list(tmp_path.iterdir())


def test_replay_requires_registered_periods():
    with pytest.raises(ValueError, match="缺少区间"):
        study.validate(None, {}, {"latest": {}})
