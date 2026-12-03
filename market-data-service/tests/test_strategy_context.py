from datetime import datetime
import json

from finscope_market_data.models import MinutePriceBar
from finscope_market_data.paper import strategy_context, strategy_feedback
from finscope_market_data.paper.engine import new_book


def test_context_never_passes_today_filings_valuations_or_news(tmp_path, monkeypatch):
    class Financial:
        valuations = {"2026-12-02": {"600001": ("公司", 10, 12, 1.2)},
                      "2026-12-03": {"600001": ("公司", 20, 24, 2.4)}}

        def __init__(self, *args):
            pass

        def report(self, code, cutoff):
            assert cutoff.startswith("2026-12-02")
            return dict(period="2026-09-30", effective="2026-12-02T17:10", roe=.1, profit=.12, revenue=.03)

        def industries(self, day):
            assert day == "2026-12-02"
            return {"600001": "设备"}

    class News:
        def __init__(self, *args):
            pass

        def window(self, start, cutoff, names):
            assert cutoff.startswith("2026-12-02")
            assert names == {"公司": "600001"}
            return {"600001": [dict(kind="合同订单", at="2026-12-02T17:00", published="2026-12-02T16:30")]}, {"2026-12-02": {"source"}}

    news = tmp_path / "fixture.db"
    news.touch()
    (tmp_path / "alpha-news-source.json").write_text(json.dumps({"path": str(news)}))
    monkeypatch.setattr(strategy_context, "FinancialHistory", Financial)
    monkeypatch.setattr(strategy_context, "NewsArchive", News)
    item = strategy_context.for_sessions(tmp_path, ["600001"], ["2026-12-03"])["2026-12-03"]["600001"]
    assert item["knownThrough"] == item["valuation"]["day"] == "2026-12-02"
    assert item["valuation"]["cap"] == 10 and item["events"][0]["kind"] == "合同订单"


def test_missed_order_has_observed_future_move_without_creating_position():
    book = new_book(10000)
    code = "600001"
    book["actionWindows"] = {code: {"from": "2026-12-03", "through": "2026-12-04"}}

    def quote(stamp, price):
        at = datetime.fromisoformat(stamp)
        bar = MinutePriceBar(symbol={"market": "SH", "code": code}, observed_at=at, frequency_minutes=5,
                             open=price, close=price, high=price+.1, low=price-.1, volume=1000)
        return at, {code: [bar]}

    at, bars = quote("2026-12-03T14:45:00+08:00", 10.)
    p = {"events": [{"code": code, "side": "BUY", "action": "未成交", "reason": "资金不足一手"}]}
    strategy_feedback.observe(book, p, bars, at)
    early, bars = quote("2026-12-04T14:55:00+08:00", 12.)
    interim = {}
    strategy_feedback.observe(book, interim, bars, early)
    assert not interim
    close, bars = quote("2026-12-04T15:00:00+08:00", 9.)
    p = {}
    strategy_feedback.observe(book, p, bars, close)
    assert round(p["missedEntryOutcomes"][0]["nextCloseMove"], 2) == -.1
    assert book["fills"] == 0 and not book["positions"] and book["cash"] == 10000
