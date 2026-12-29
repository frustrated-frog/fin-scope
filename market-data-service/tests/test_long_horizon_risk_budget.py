from copy import deepcopy
from statistics import stdev
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import budget_study, path_scores, quality_accounts, risk_budget as model, signals
from test_long_horizon_path_scores import bars, grid
from test_long_horizon_quality_accounts import sample


def test_market_scale_uses_sample_deviation_and_cannot_leverage():
    assert model.budget(np.ones(21)) == (0., 1.)
    returns = [.02, -.02] * 10
    sigma, scale = model.budget(np.cumprod([1., *(1 + v for v in returns)]))
    assert sigma == pytest.approx(stdev(returns) * 252 ** .5)
    assert scale == pytest.approx(.18 / sigma)
    assert 0 < scale < 1


@pytest.mark.parametrize("levels", [np.ones(20), np.ones(22), [0.] * 21, [np.nan] * 21, [np.inf] * 21])
def test_missing_or_malformed_index_blocks_allocation(levels):
    with pytest.raises(ValueError, match="收盘"):
        model.budget(levels)


def test_fixed_controls_current_budget_and_lagged_pool_use_no_future_quotes():
    codes, data, day = grid()
    data.values[0, 0, 2] = 0
    frame = SimpleNamespace(codes=codes, returns=np.random.default_rng(5).normal(size=(60, len(codes))))
    base = SimpleNamespace(frame=frame, scores={model.BASE: np.linspace(1., 0., len(codes))},
                           audit=dict(day=day, scoreDigest="ok"))
    old = path_scores.section(base, data)
    tape = SimpleNamespace(index=np.array([1., 1.1] * 11), days=[None] * 20 + [day, "future"])
    new = model.adjust(tape, {20: old}, data)[20]
    assert set(model.RULES) == set(new.weights) == set(new.scores)
    for key in (model.ORIGINAL, model.BASE):
        assert old.choose(key, {}) == new.choose(key, {})
        assert new.weights[key] == signals.WEIGHT
    assert new.weights["FIXED"] == .75 * signals.WEIGHT
    assert new.weights[model.MAIN] == new.weights["LAG_RISK"] == new.weights["RISK_BASE"] < signals.WEIGHT
    assert codes[2] in new.pools[model.MAIN] and codes[2] not in new.pools["LAG_RISK"]
    assert new.scores[model.MAIN] is new.scores[model.ORIGINAL] is new.scores["FIXED"]
    tape.index[21] = np.nan
    assert model.adjust(tape, {20: old}, data)[20].audit == new.audit


def test_sizing_changes_executable_quantities_not_selection_or_execution_time():
    tape, frames, columns, start, end = sample()
    inputs = {i: SimpleNamespace(prices=v.prices, audit=v.audit, choose=v.choose,
                                 weights=dict(REPORT=signals.WEIGHT, DIRECT=.5 * signals.WEIGHT))
              for i, v in frames.items()}
    _, groups, _ = quality_accounts.launch(tape, inputs, columns, start, end, rules=("REPORT", "DIRECT"))
    full = groups["REPORT"]["base"]
    half = groups["DIRECT"]["base"]
    assert full["selections"][0] == half["selections"][0]
    assert 0 < half["curve"][0]["exposure"] < full["curve"][0]["exposure"]
    assert not groups["DIRECT"]["delay"]["curve"][0]["holdings"]
    inputs[start].weights["DIRECT"] = .1
    with pytest.raises(ValueError, match="超过"):
        quality_accounts.launch(tape, inputs, columns, start, end, rules=("DIRECT",))


def test_haircut_only_affects_untradable_value_and_reverts_after_reopening():
    tape = SimpleNamespace(bars=bars(2, 2))
    tape.bars["volume"][0, 0] = 0
    tape.bars["close"][0, 0] = 0
    tape.bars["close"][1, 0] = 99
    orders = [dict(kind="BUY", code=c, day="0", filled=10) for c in ("A", "B")]
    book = dict(capital=400., orders=orders, curve=[
        dict(day="0", cash=80., receivable=20., equity=400., stale=1, holdings=2),
        dict(day="1", cash=80., receivable=20., equity=1190., holdings=2)])
    before = deepcopy(book)
    value = model.stress(book, tape, {"0": 0, "1": 1}, {"A": 0, "B": 1})
    assert value["days"] == 1 and value["peak"] == .5
    assert value["drawdown"] == pytest.approx(-.10)
    assert book == before
    book["curve"][0]["stale"] = 2
    with pytest.raises(ValueError, match="估值"):
        model.stress(book, tape, {"0": 0}, {"A": 0, "B": 1})


def test_changed_overnight_control_or_missing_archives_stop_before_publish(tmp_path):
    with pytest.raises(ValueError, match="对照账本"):
        budget_study.source(tmp_path, {"digest": "missing"})
    old = {"past": {"trials": [{"accounts": {model.ORIGINAL: {"net": .2}}}]}}
    with pytest.raises(ValueError, match="净值"):
        budget_study.check(tmp_path, old, "past", 0, None, {}, {model.ORIGINAL: {"net": .21}})
