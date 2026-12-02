from datetime import date, timedelta
from types import SimpleNamespace as NS
from finscope_market_data.paper import alpha_mechanisms as m
from finscope_market_data.paper.alpha_comparison import daily_corr


def test_shock_requires_next_session_confirmation_and_known_news_coverage(monkeypatch, tmp_path):
    days = [str(date(2026, 9, 1) + timedelta(days=j)) for j in range(25)]
    c = "000001"
    universe = {c: ("甲公司", 100, 10, 1)}
    hist = NS(valuations={d: universe for d in days}, report=lambda *_: None)
    monkeypatch.setattr(m, "FinancialHistory", lambda *_: hist)
    monkeypatch.setattr(m, "candidates", lambda *_: [])
    g1 = [(c, -0.05, -0.08, 1.8, 0.05)] + [(str(i), -0.02, -0.015, 1, 0.04) for i in range(1, 7)]
    g2 = [(c, -0.04, 0.02, 1.3, 0.07)] + [(str(i), -0.02, -0.01, 1, 0.05) for i in range(1, 7)]
    p = NS(
        days=days,
        index={d: {"close": 100} for d in days},
        prices={d: {c: NS(low=9, close=10, high=10, amount=100)} for d in days},
        groups={days[22]: [(-0.02, "甲", False, g1)], days[23]: [(-0.01, "甲", False, g2)]},
    )
    spec = {"formula": "r20 / max(risk, 0.01) if r20>0 and risk < 0.035 else 0"}

    def run(negative, covered):
        ev = {c: [dict(at=days[22], kind="重大不利")]} if negative else {}
        news = NS(window=lambda *_: (ev, {d: ("a", "b") if covered else () for d in days}))
        return m.build(p, tmp_path, news, spec)[0]["rev2"]

    assert not run(False, True)[days[22]]
    assert run(False, True)[days[23]][0][0] == c
    assert not run(True, True)[days[23]]
    assert not run(False, False)[days[23]]


def test_no_correlation_for_all_cash_history():
    assert daily_corr({"curve": [{"net": 0}, {"net": 0}]}, {"curve": [{"net": 0}, {"net": 0.01}]}) is None
