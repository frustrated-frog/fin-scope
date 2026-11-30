from datetime import datetime, timedelta
from types import SimpleNamespace

from finscope_market_data.paper import alpha
from finscope_market_data.paper.engine import SHANGHAI


def test_delayed_entry_uses_original_cohort_and_common_end_without_future_scores(monkeypatch):
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    codes = ["A", "B", "C"]
    panel = {c: [] for c in codes}
    for day in range(17):
        t = alpha.session_at(at, day)
        for k, c in enumerate(codes):
            for stamp in [t, t + timedelta(minutes=5)]:
                p = 10 * (1 + k / 100) ** day
                panel[c].append(SimpleNamespace(observed_at=stamp, open=p, high=p+1, low=p-1, close=p,
                                                volume=100, estimated_volume=False, dailyWindow=[], actionsVerified=True, actions=[]))
    monkeypatch.setattr(alpha, "selection", lambda rows, cfg, members: ([], {}, {c: k+1 for k,c in enumerate(members)}))
    study = alpha.research(panel, [dict(at=at.isoformat(), codes=codes)], {})
    rows = [r for r in study["rows"] if r["horizon"] == 5 and r["group"] == 2]
    assert [r["days"] for r in rows] == [12, 12, 12]
    assert rows[0]["gross"] > rows[1]["gross"] > rows[2]["gross"] > 0
    scores = dict(A=1, B=2, C=3, old=0)
    historical = alpha.signals(study, scores, codes, at, "test")
    assert historical["C"]["expectedExcess"] is None and "old" not in historical
    future = alpha.signals(study, scores, codes, alpha.session_at(at, 17), "test")["C"]
    assert future["expectedExcess"] > 0 and future["sampleDays"] == 14
    assert future["expires"] > future["at"]


def test_ties_share_bucket_and_short_samples_do_not_predict():
    at = datetime(2026, 11, 2, 10, 15, tzinfo=SHANGHAI)
    assert alpha.groups(dict(a=3,b=3))["a"] == alpha.groups(dict(a=3,b=3))["b"]
    study = dict(through="2026-10-30", rows=[dict(clock="10:15", group=2,horizon=3,delay=0,days=2,positiveDays=1)])
    assert alpha.signals(study, dict(a=4), ["a"], at, "trend")["a"]["expectedReturn"] is None
