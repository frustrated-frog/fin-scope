from types import SimpleNamespace as NS
from datetime import datetime
from finscope_market_data.paper.alpha_tape import summarize
from finscope_market_data.paper.alpha_replay import historical


def b(t, **kw):
    return NS(
        ended_at=datetime.fromisoformat("2026-09-07T" + t),
        **dict(dict(open=10, high=11, low=9, close=10, volume=2000, amount=20000), **kw),
    )


def test_no_proxy_volume_or_later_open():
    seq = [b("09:35", volume=None), b("09:40"), b("15:00", close=12)]
    assert summarize(seq) == {"2026-09-07": {"close": 12}}


def test_forward_capacity_unadjusted_lots_and_no_replacement_order():
    days = ["2026-09-04", "2026-09-07", "2026-09-08"]
    p = NS(
        days=days,
        names={},
        index={d: {"close": 100} for d in days},
        prices={d: {"000001": b("15:00", close=5)} for d in days},
    )
    tape = NS(
        close=lambda c, d: 34 if c == "600123" else 10,
        first=lambda c, d: b("09:35") if d == days[1] else None,
    )
    r = historical(
        p,
        tape,
        days[1:],
        {d: [("600123", "甲", "贵"), ("000001", "甲", "测试")] for d in days},
        "ai",
        10000,
        1,
        0.06,
    )
    assert r["fills"] == 1 and r["orders"][0]["quantity"] == 100 and r["orders"][0]["code"] == "000001"
    assert r["orders"][1]["action"] == "未成交" and r["issues"]["缺首根五分钟线"] == 1
    assert abs(sum(x["pnl"] for x in r["contributions"]) - r["net"] * 10000) < 0.01
