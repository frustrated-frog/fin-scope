import numpy as np
import pytest

from finscope_market_data import factor_library, portfolio_covariance as cov
from finscope_market_data.pricing_factors import KEYS


def test_estimators_weight_samples_and_shrink():
    x = np.random.default_rng(12).normal(size=(45, 4)) / 100
    x[-8:] *= 4
    sample, _ = cov.estimate_matrix(x, "SAMPLE")
    exp, opts = cov.estimate_matrix(x, "EWMA")
    shrunk, params = cov.estimate_matrix(x, "LEDOIT_WOLF")
    assert np.allclose(sample, np.cov(x.T))
    assert exp.trace() > sample.trace() and opts["decay"] == .94
    assert 0 < params["shrinkage"] <= 1
    assert np.linalg.eigvalsh(shrunk).min() > 0
    assert cov.estimate_matrix(x[:, :1], "SAMPLE")[0].shape == (1, 1)


def test_six_factor_recovery_and_missing_session(tmp_path):
    rng = np.random.default_rng(25)
    days = cov.sessions("2026-11-30", 40)
    x = rng.normal(size=(40, 6)) * .007
    b = rng.normal(size=(2, 6))
    y = x @ b.T + .0001
    rows = [dict(day=d, prior=p, formed=p, values=dict(zip(KEYS, vals.tolist())))
            for d,p,vals in zip(days[1:], days, x)]
    factor_library.publish(tmp_path, rows, "1")
    matrix, model = cov.style_matrix(tmp_path, days, y, ["A","B"])
    assert np.allclose(matrix, b @ np.cov(x.T) @ b.T)
    assert np.allclose(model["loading"]["A"], b[0])
    assert model["factorVersion"] == factor_library.VERSION
    rows[-1]["values"]["size"] = None
    factor_library.publish(tmp_path, rows, "2")
    matrix, model = cov.style_matrix(tmp_path, days, y, ["A","B"])
    assert matrix is None and model["reason"]


def test_store_read_bounds_exclude_future_and_suspended_stock(tmp_path):
    day = "2026-10-27"
    days = cov.sessions(day, 10)
    class Prices:
        def research_prices(self, symbols, start, end):
            assert end == day and start == days[0]
            bars = {d: (8, 8 + i*i*.02, "QFQ", 20, 100) for i,d in enumerate(days)}
            return {"SH:600001": bars, "SZ:000001": {**bars, days[3]: None}}
    names = {"600001", "000001"}
    matrix, tilt, meta = cov.fit(names, names, day, 10, "EWMA", tmp_path, Prices())
    assert set(matrix) == {"600001"} and set(tilt) == names
    assert meta["observations"] == 10


def test_managed_decision_uses_selected_model_and_freezes_risk_inputs(tmp_path):
    from finscope_market_data.paper import managed_engine as engine, portfolio_factor_model
    from finscope_market_data.paper.managed_decision import decide
    from finscope_market_data.paper.desk_replay import StudyQuery

    names = ["600001", "000001"]
    day = "2026-11-30"
    dates = cov.sessions(day, 40)
    rng = np.random.default_rng(424)
    x = rng.normal(size=(40, 6))*.007
    y = x @ rng.normal(size=(6, 2)) + rng.normal(size=(40,2))*.002
    closes = 10*np.cumprod(1+np.vstack([np.zeros(2), y]), axis=0)
    rows = [dict(day=d, prior=p, formed=p, values=dict(zip(KEYS,v.tolist())))
            for p,d,v in zip(dates,dates[1:],x)]
    factor_library.publish(tmp_path, rows, "1")
    class Prices:
        def research_prices(self, symbols, start, end):
            return {symbol:{d:(10,float(px),"QFQ",1000,1e6) for d,px in zip(dates,closes[:,i])}
                    for i,symbol in enumerate(["SH:600001","SZ:000001"])}
    for model in cov.MODELS:
        q = StudyQuery(mode="portfolio", version=1, riskModel=model, riskDays=40,
                       capital=100000, method="MIN_VARIANCE", riskCap=.08)
        spec = engine.PortfolioSpec(name="模型集成", policy=q)
        matrix, tilt, details = portfolio_factor_model.fit(names, names, {}, {}, {}, day, q, tmp_path/"paper.db", Prices())
        context = dict(day=day, equity=q.capital, cash=q.capital, raw=dict.fromkeys(names,.45),
                       sectors=dict.fromkeys(names,"行业"), covariance=matrix, tilt=tilt, model=details,
                       rows={c:dict(price=10,shares=0,sellable=0,stale=False,dailyVolume=1e7) for c in names})
        result = decide(context, spec)
        assert not result["blocked"] and result["risk"]["model"]["used"] == model
        assert result["risk"]["desired"]["vol"] <= q.riskCap+1e-8
        assert len(result["risk"]["model"]["stockCov"]["codes"]) == 2
        if model == "STYLE6_V1":
            target = result["risk"]["target"]
            assert set(target["exposure"]) == set(KEYS)
            assert sum(target["sources"].values()) == pytest.approx(target["vol"])
