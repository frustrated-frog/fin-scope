from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import factor_replay, market, path_scores as model, signals


def bars(days, codes):
    data = np.zeros((days, codes), dtype=market._BAR)
    for key in ("amount", "volume", "previous", "opening", "close"):
        data[key] = 10
    return data


def grid(n=120):
    codes = np.asarray([f"{i:06}" for i in range(n)])
    months = tuple(f"{2020+i//12}-{i%12+1:02}-28" for i in range(15))
    values = np.ones((15, 4, n))
    values[:, 0] = 5
    values[:, 1] = np.arange(n) % 5
    values[:, 2] = np.arange(n)
    values[:, 3] = -np.arange(n)
    data = model.History(months, {c: i for i, c in enumerate(codes)}, np.full(15, 5), values)
    return codes, data, months[12]


def test_wins_ties_ex_right_reference_and_invalid_days():
    rows = bars(4, 2)
    rows["close"][:, 0] = [11., 9., 10., 12.]
    rows["opening"][:, 0] = [9., 12., 10., 10.]
    rows["amount"][2, 0] = 0.
    rows["opening"][1, 1] = np.nan
    rows["volume"][2, 1] = 0
    rows["previous"][3, 1] = 0
    count, wins, overnight, total = model.month(rows, np.array([100., 110., 110., 110., 110.]))
    assert count.tolist() == [3, 1] and wins.tolist() == [1.5, 0.]
    assert overnight == pytest.approx([np.log(.9 * 1.2), 0.])
    assert total == pytest.approx([np.log(1.1 * .9 * 1.2), 0.])
    with pytest.raises(ValueError, match="指数"):
        model.month(rows, np.array([np.nan, 110., 110., 110., 110.]))


def test_month_alignment_code_change_and_no_double_counted_bridge():
    prior = model.History(("2021-12-31",), {"302132": 0}, np.array([2]), np.ones((1, 4, 1)))
    series = SimpleNamespace(months=(*prior.months, "2022-01-31"), columns={"000001": 0, "302132": 1})
    tape = SimpleNamespace(codes=("300114", "000001"), days=("2021-12-30", "2021-12-31", "2022-01-31"),
                           bars=bars(3, 2), index=[1., 1., 1.])
    tape.bars["opening"][:, 0] = 20.
    data = model.history(tape, series, prior)
    assert data.days.tolist() == [2, 1]
    assert data.values[0, 0].tolist() == [0., 1.]
    assert data.values[1, 2].tolist() == pytest.approx([0., np.log(2.)])
    tape.codes = ("300114", "302132")
    with pytest.raises(ValueError, match="多个"):
        model.history(tape, series, prior)


def test_threshold_requires_all_months_and_eighty_percent_even_for_delisted_codes():
    codes, data, day = grid()
    data.values[1:12, 0, 0] = 4
    data.values[1:12, 0, 1] = 4
    data.values[3, 0, 1] = 3
    data.values[7, 0, 2] = 0
    (c, o, g), common, guard, audit = model.factors(codes, data, day, 1)
    assert codes[0] in common and not common.intersection(codes[1:3])
    assert audit == dict(first=data.months[1], last=data.months[11], days=55, eligible=118, excluded=12)
    assert o[-1] == g[0] == 1 and c[3] == c[8] and codes[0] not in guard
    data.values[:, 0, :25] = 0
    with pytest.raises(ValueError, match="合格池"):
        model.factors(codes, data, day, 1)


def test_ties_at_boundary_keep_the_entire_group():
    codes, data, day = grid(101)
    data.values[:, 2, 9:12] = 10
    (c, o, g), _, valid, _ = model.factors(codes, data, day, 1)
    assert o[9] == o[10] == o[11] == .1
    assert valid == set(codes[9:])


def test_signal_month_and_future_cannot_change_scores_and_lag_preserves_base():
    codes, data, day = grid()
    base = np.linspace(1., 0., len(codes))
    frame = SimpleNamespace(codes=codes, returns=np.random.default_rng(5).normal(size=(60, len(codes))))
    original = SimpleNamespace(frame=frame, scores={model.BASE: base}, audit=dict(day=day, scoreDigest="ok"))
    sample = model.section(original, data)
    assert set(sample.scores) == set(model.RULES)
    assert sample.choose(model.BASE, {}) == signals.ranks(frame, base, {})
    assert sample.scores[model.MAIN] is sample.scores["SMOOTH"]
    assert sample.pools[model.MAIN] == sample.pools["GUARD"] == sample.pools["TOTAL"]
    assert set(sample.choose(model.MAIN, {codes[0]})).issubset(sample.pools[model.MAIN])
    assert sample.audit["late"]["last"] == data.months[10]
    data.values[12:] = np.nan
    assert sample.audit == model.section(original, data).audit
    data.values[11, 1, 0] += 5
    changed = model.section(original, data)
    assert not np.array_equal(changed.scores[model.MAIN], sample.scores[model.MAIN])
    assert np.array_equal(changed.scores["LAG"], sample.scores["LAG"])
    assert list(original.scores) == [model.BASE]


def test_bad_grid_and_changed_baseline_fail_closed(monkeypatch):
    codes, data, day = grid()
    with pytest.raises(ValueError, match="十一整月"):
        model.factors(codes, data, data.months[10], 1)
    with pytest.raises(ValueError, match="滞后"):
        model.factors(codes, data, day, 0)
    with pytest.raises(ValueError, match="月份"):
        model.factors(codes, replace(data, months=("2019-11-29", *data.months[1:])), day, 2)
    monkeypatch.setattr(factor_replay.income_scores, "frames", lambda *_: {})
    with pytest.raises(ValueError, match="原组合"):
        factor_replay.frames(None, None, "past", [{}], model.section, data)
