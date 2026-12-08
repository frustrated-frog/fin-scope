from datetime import datetime, timedelta
import json

from finscope_market_data.models import MinutePriceBar
from finscope_market_data.paper import existing_strategy_forward as forward, ridge_pair, signal_studies
from finscope_market_data.paper.engine import SHANGHAI
from finscope_market_data.paper.lab import PaperLab


def test_registered_pair_trades_shared_signals_with_independent_cash_and_mature_lots(tmp_path):
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    stamp = datetime(2026, 12, 3, 18, tzinfo=SHANGHAI)
    codes = ["600001", "600002", "600003"]
    digest = "a" * 64
    rule = dict(kind="python", name="原模型", hypothesis="假设", factor="评分", code="def decide(ctx): pass",
                image="sha256:" + digest, snapshot=digest, sdkVersion=3, exDateAccounting=True)
    model = dict(formulas={"r": {"tree": "return5m"}}, features=["r"], mean=[0], scale=[1],
                 coefficients=[1], intercept=0)
    terms = ridge_pair.TERMS
    pair = dict(capital=100000, count=3, hold=3, pooled=True, net=.01)
    evidence = dict(snapshot=digest, start="2026-11-17", end="2026-11-26",
                    portfolios=dict(terms=terms.model_dump(), pairs=[pair]))
    signal_studies.publish(tmp_path, dict(asOf=stamp.isoformat(), records=[dict(version=3, kind="horizons", result=evidence)]))
    with lab.db() as db:
        spec = dict(pool="COHORT", source="固定股票池", origin="回测", codes=codes, capital=10000, rule=rule)
        history = dict(validationMode="RIDGE", researchSnapshots=[digest], model=model,
                       members=[dict(code=c, joined=stamp.isoformat()) for c in codes])
        db.execute("INSERT INTO paper_version VALUES(3,'ridge',?,?,?)",
                   (json.dumps(spec), json.dumps(history), stamp.isoformat()))
    identifier = forward.register_ridge_pair(lab, stamp)
    assert forward.register_ridge_pair(lab, stamp + timedelta(hours=1)) == identifier
    with lab.db() as db:
        assert forward.ridge_pair_status(db, "2026-12-02") is None
        pending = forward.ridge_pair_status(db)
        assert pending["firstSession"] == "2026-12-04" and pending["spread"] is None
        assert all(a["cash"] == 100000 and a["fills"] == 0 for a in pending["arms"])
        book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (identifier,)).fetchone()[0])

    def tick(day, clock, *, delay=1, verified=codes):
        end = datetime.fromisoformat(f"2026-12-{day}T{clock}").replace(tzinfo=SHANGHAI)
        book["actionWindows"] = {c: {"through": end.date().isoformat()} for c in verified}
        history = {}
        for i, c in enumerate(codes):
            bar = MinutePriceBar(symbol=dict(code=c, market="SH"), observed_at=end, open=10, close=10, high=11,
                                 low=9, volume=100000, frequency_minutes=5)
            history[c] = [bar.model_copy(update=dict(multiTimeframe={"return5m": i}, completedBars={}))]
        return ridge_pair.advance_pair(book, history, end, lambda: end + timedelta(seconds=delay), codes, 100000)

    signal = tick("04", "14:45")
    assert list(signal["weights"]) == list(signal["controlLedger"]["weights"]) == list(reversed(codes))
    assert signal["weights"] == dict(zip(codes, [1/6, 2/6, 3/6]))
    assert list(signal["scores"]) == list(reversed(codes))
    assert signal["controlLedger"]["weights"] == dict.fromkeys(codes, 1/3)
    assert all(e["action"] == "信号" for e in signal["events"])
    assert tick("04", "14:50")["fills"] == 0
    friday = tick("04", "14:55")
    assert friday["holdings"] != friday["controlLedger"]["holdings"]
    assert friday["fills"] == friday["controlLedger"]["fills"] == 3
    assert tick("07", "09:35")["events"] == []
    tick("07", "14:45", delay=301)
    late = tick("07", "14:55")
    assert all(e["action"] == "未成交" for e in late["events"] + late["controlEvents"])
    tick("08", "14:45")
    missed = tick("08", "15:00")
    assert all(e["reason"] == "已错过指定五分钟入场行情" for e in missed["events"] + missed["controlEvents"])
    assert not book["pending"] and not book["control"]["pending"]
    due = tick("09", "09:35", verified=codes[1:])
    assert set(due["holdings"]) == set(due["controlLedger"]["holdings"]) == {codes[0]}
    assert codes[0] in due["stale"]
    assert not tick("09", "09:40")["events"]
    assert not tick("10", "09:35")["holdings"]
    close = tick("10", "15:00")
    with lab.db() as db:
        for point in (missed, due, close):
            db.execute("INSERT INTO paper_point VALUES(?,?,?)", (identifier, point["at"], json.dumps(point)))
        assert forward.ridge_pair_status(db, "2026-12-09")["commonCloses"] == 1
        status = forward.ridge_pair_status(db)
        assert status["commonCloses"] == 2 and status["spread"] == (close["equity"]-close["control"])/100000
        assert [r["fills"] for r in status["arms"]] == [6, 6]
