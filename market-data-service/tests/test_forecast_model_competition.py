from __future__ import annotations

from datetime import date, timedelta
import math

import pytest

from finscope_market_data.forecast.features import ForecastSample
from finscope_market_data.forecast.model_competition import (
    ConstrainedStackingModel,
    RegimeAwareLogisticModel,
    run_model_competition,
)


def samples(count: int) -> list[ForecastSample]:
    first = date(2010, 1, 1)
    result: list[ForecastSample] = []
    for index in range(count):
        signal = math.sin(index / 9.0)
        nonlinear = signal * signal
        positive = nonlinear > 0.45
        result.append(ForecastSample(
            signal_date=(first + timedelta(days=index)).isoformat(),
            entry_date=(first + timedelta(days=index + 1)).isoformat(),
            exit_date=(first + timedelta(days=index + 6)).isoformat(),
            features=(signal, nonlinear, math.cos(index / 13.0)),
            net_return=0.02 if positive else -0.02,
        ))
    return result


def test_model_competition_selects_only_from_development_validation() -> None:
    history = samples(600)

    result = run_model_competition(history, independent_stride_days=5)

    assert len(result.candidates) == 6
    assert {item.code for item in result.candidates} == {
        "LOGISTIC",
        "BOOSTED_STUMPS",
        "HISTOGRAM_GB",
        "REGIME_LOGISTIC",
        "STACKED",
        "RULE_BASELINE",
    }
    assert sum(item.selected for item in result.candidates) == 1
    assert result.selected_model in {item.code for item in result.candidates}
    assert all(item.selection_sample_count > 0 for item in result.candidates)
    assert all(item.validation_fold_count >= 3 for item in result.candidates)
    assert all(item.brier_std >= 0 for item in result.candidates)
    assert result.selection_end_date < result.calibration_start_date
    assert result.calibration_start_date == history[int(len(history) * 0.60)].signal_date
    selected_validation = history[
        max(80, int(int(len(history) * 0.60) * 0.75)) : int(len(history) * 0.60) : 5
    ]
    expected_last_mature = max(
        item.signal_date
        for item in selected_validation
        if item.exit_date < result.calibration_start_date
    )
    assert result.selection_end_date == expected_last_mature
    assert "锁定测试" in result.selection_rule


def test_model_competition_is_deterministic_and_bounded() -> None:
    first = run_model_competition(samples(600), independent_stride_days=5)
    second = run_model_competition(samples(600), independent_stride_days=5)

    assert first == second
    assert all(0 <= item.brier_score <= 1 for item in first.candidates)
    assert all(item.log_loss >= 0 for item in first.candidates)


def test_regime_model_falls_back_to_global_probability_for_small_regimes() -> None:
    history = samples(180)

    model = RegimeAwareLogisticModel.fit(history, minimum_regime_samples=500)

    assert model.regime_models == ()
    assert model.predict(history[-1].features) == model.global_model.predict(
        history[-1].features
    )


def test_each_competition_fold_purges_labels_that_exit_after_validation_starts() -> None:
    result = run_model_competition(samples(600), independent_stride_days=5)

    assert len(result.fold_audits) >= 3
    assert all(
        audit.training_last_exit_date < audit.validation_start_date
        for audit in result.fold_audits
    )
    assert all(audit.validation_sample_count > 0 for audit in result.fold_audits)


def test_constrained_stacking_weights_are_non_negative_bounded_and_normalized() -> None:
    model = ConstrainedStackingModel.fit(samples(360))

    weights = [weight for _, _, weight in model.weighted_models]

    assert sum(weights) == pytest.approx(1.0)
    assert all(0 <= weight <= 0.60 for weight in weights)
    assert 0.01 <= model.predict(samples(1)[0].features) <= 0.99


def test_outer_fold_component_probabilities_match_separate_fits_and_scalar_calls():
    from finscope_market_data.forecast.model_competition import fit_model
    from finscope_market_data.forecast.qualification import predict_many

    history = samples(220)
    training = history[:180]
    rows = [item.features for item in history[190:]]
    stack = ConstrainedStackingModel.fit(training)
    estimates = stack.component_predictions(rows)
    for code, _, _ in stack.weighted_models:
        independent = fit_model(code, training)
        assert estimates[code] == tuple(independent.predict(row) for row in rows)
    assert estimates["STACKED"] == tuple(stack.predict(row) for row in rows)
    assert predict_many(stack, rows) == estimates["STACKED"]


def test_histogram_handles_empty_or_single_class_rows_and_rejects_truncated_outputs():
    from types import SimpleNamespace
    from finscope_market_data.forecast.model_competition import fit_model
    from finscope_market_data.forecast.qualification import predict_many

    model = fit_model("HISTOGRAM_GB", samples(1) * 120)
    rows = [item.features for item in samples(2)]
    assert predict_many(model, []) == ()
    assert predict_many(model, rows) == (.01, .01)
    with pytest.raises(ValueError, match="行数"):
        predict_many(SimpleNamespace(predict_many=lambda data: (.7,)), rows)


def test_walk_batches_stop_at_refits_and_keep_each_daily_matured_baseline(monkeypatch):
    from finscope_market_data.forecast import walk_forward

    history = samples(500)
    fits, batches = [], []

    class Fitted:
        def __init__(self, training):
            self.last = training[-1].exit_date
            fits.append(self.last)

        def predict_many(self, rows):
            batches.append(len(rows))
            return tuple(.5 + row[0] / 4 for row in rows)

    monkeypatch.setattr(walk_forward, "_fit_model", lambda code, training: Fitted(training))
    report = walk_forward.validate_walk_forward(history, model_code="HISTOGRAM_GB")
    count = len(report.observations)
    assert batches == [300, 60, 60, 60, count - 180]
    signals = {item.signal_date: item for item in history}
    for i, result in enumerate(report.observations):
        matured = [s for s in history if s.exit_date < result.signal_date]
        if i % 60 == 0:
            assert fits[1 + i // 60] == matured[-1].exit_date
        assert result.training_through == fits[1 + i // 60] < result.signal_date
        assert result.probability == .5 + signals[result.signal_date].features[0] / 4
        assert result.baseline_probability == sum(s.positive for s in matured) / len(matured)


def test_stump_partitions_skip_duplicate_and_empty_splits_and_keep_tie_order():
    from dataclasses import replace
    from finscope_market_data.forecast.model_competition import BoostedStumpModel, _stump_splits

    data = [replace(s, features=(float(i >= 6),) * 2 + (3.,), net_return=.01 if i >= 6 else -.01)
            for i, s in enumerate(samples(12))]
    assert [(d, threshold, n) for d, threshold, _, _, n in _stump_splits(data)] == [(0, 0., 6), (1, 0., 6)]
    model = BoostedStumpModel.fit(data)
    assert len(model.stumps) == 12 and all(d == 0 for d, *_ in model.stumps)
    assert model.stumps[0] == (0, 0., -.125, .125)
    assert BoostedStumpModel.fit(data[:6]).stumps == ()
    with pytest.raises(ValueError, match="有限"):
        BoostedStumpModel.fit([replace(data[0], features=(math.nan,))])
