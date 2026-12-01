from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from finscope_market_data.factor_evaluation import FactorDiagnostics, scores, turnover
from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.research_features import HistoricalFeatures


def test_feature_window_is_exact_and_suspension_resets_history():
    days = [date(2026, 6, 1)]
    for _ in range(24):
        days.append(next_session(days[-1]))
    days = list(map(str, days))
    keys = ["SZ:000001", "SH:600000"]
    bars = {key: {d: (100, 100+i, "QFQ", 1000, 5000+i) for i,d in enumerate(days)} for key in keys}
    bars[keys[1]].pop(days[9])
    features = HistoricalFeatures(keys, days, bars, None)
    frame = features.technical(days[20], keys)
    assert frame.at[keys[0], "relative_momentum_20"] == pytest.approx(.2)
    assert frame.at[keys[0], "amount_ratio_20"] == pytest.approx(5020 / 5009.5)
    assert np.isnan(frame.at[keys[1], "relative_momentum_20"])
    assert features.technical(days[20], ["SH:unknown"]).isna().all(axis=None)
    assert frame.at[keys[1], "momentum_5"] == pytest.approx(120/115-1)
    assert np.isfinite(features.technical(days[19], keys).at[keys[0], "avg_amount_20"])
    assert features.technical(days[19], keys)["relative_momentum_20"].isna().all()


def test_neutral_scores_and_same_day_factor_spread():
    frame = pd.DataFrame(dict(cap=np.arange(1,10), pe=[4,5,3,10,4,2,100,30,1], industry=["A"]*4+["B"]*4+[None]))
    v = scores(frame, "pe", "NEUTRAL")
    assert len(v) == 8 and v.std(ddof=0) == pytest.approx(1.)
    assert all(abs(x) < 1e-9 for x in v.groupby(frame.industry).mean())
    assert abs(v.dot(np.log(frame.cap.loc[v.index]))) < 1e-9
    assert turnover({"A", "B"}, {"A","C"}) == .5
    diag = FactorDiagnostics(["pe"])
    diag.decay[5] = [dict(ic=.1,rankIc=.1,spread=None),dict(ic=.2,rankIc=.2,spread=.03)]
    row = diag.result()["decay"][1]
    assert row["spreadDays"] == 1 and row["spread"] == .03
