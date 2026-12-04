from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from finscope_market_data.paper import cross_alpha_evidence, cross_attribution, cross_signals


def test_forward_labels_use_next_open_and_only_mature_contiguous_windows():
    days = [f"2026-09-{i:02d}" for i in range(1, 8)]
    features = SimpleNamespace(
        dates={day: i for i, day in enumerate(days)},
        keys=pd.Index(["SH:600001", "SH:600002", "SH:600003"]),
        close=np.full((7, 3), 12.),
        streak=np.tile([7, 4, 7], (7, 1)),
    )
    panel = SimpleNamespace(
        features=features,
        members={days[0]: {code: {} for code in features.keys}},
        prices={
            "SH:600001": {days[1]: (10., 11., "QFQ", 10)},
            "SH:600002": {days[1]: (10., 11., "QFQ", 10)},
            "SH:000300": {days[1]: (100., 102., "NONE", 10)},
        },
        index={day: 110. for day in days},
    )
    assert not cross_alpha_evidence.forward_returns(panel, days[0], days[:5])
    labels = cross_alpha_evidence.forward_returns(panel, days[0], days[:6])
    assert set(labels) == {5}
    assert labels[5].to_dict() == {"SH:600001": pytest.approx(.1)}


def test_buckets_do_not_promote_stocks_that_have_missing_future_outcomes():
    score = pd.Series(np.arange(90, dtype=float))
    outcome = pd.Series(np.arange(60, dtype=float))
    result = cross_alpha_evidence.slice_metrics(score, outcome)
    assert result["signals"] == 90
    assert result["counts"] == [30, 30, 0]
    assert result["spread"] is None
    assert result["rankIc"] == pytest.approx(1.)


def test_regression_scores_signal_after_fit_and_handles_singular_factors():
    rng = np.random.default_rng(11)
    stock = rng.normal(0, .02, (12, 60))
    market = rng.normal(0, .01, 60)
    styles = rng.normal(0, .01, (60, 2))
    scores = cross_signals.residual_scores(stock, market, styles)
    assert np.isfinite(scores).all()
    raised = stock.copy()
    raised[0, 40:] += .15
    assert cross_signals.residual_scores(raised, market, styles)[0] > scores[0]
    styles[:, 0] = market
    assert np.isnan(cross_signals.residual_scores(stock, market, styles)).all()


def test_earnings_acceleration_uses_only_known_comparable_vintages():
    panel = object.__new__(cross_signals.ResearchPanel)
    panel.filing_versions = {
        ("600001", "2025-12-31"): [
            dict(effective="2026-03-05T15:00:00", profit=.16),
            dict(effective="2026-05-03T15:00:00", profit=.81),
        ]
    }
    current = dict(period="2026-03-31", profit=.30)
    assert panel.acceleration("600001", "2026-04-24", current) == pytest.approx(.14)
    assert panel.acceleration("600002", "2026-04-24", current) is None


def test_attribution_reconciles_cash_fills_and_marks_on_first_day():
    first = "2026-10-09"
    prior = "2026-10-08"
    facts = SimpleNamespace(valuations={prior: {"600001": ("", 1., None, None)}},
                            industries=lambda _day: {"600001": "机械"})
    report = cross_attribution.Attribution(facts, [prior, first], first, first, 10000.)
    point = dict(at=first + "T15:00:00+08:00", equity=10095., stale=[], events=[])
    book = dict(positions={"600001": {"price": 11., "lots": [(first, 100)]}})
    report.record(0, first, book, point, [dict(action="成交", code="600001", side="BUY", price=10., quantity=100, fee=5.)])
    side = report.result()["strategy"]
    assert side["net"] == pytest.approx(.0095)
    assert side["industries"] == [{"key": "机械", "contribution": pytest.approx(.0095)}]
    assert side["unallocated"] == 0.
