from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from finscope_market_data.paper.alpha_pair import Allocation, build_block, match_book, close, rolling
from finscope_market_data.paper.engine import new_book


def pair():
    return dict(
        spec=dict(days=20, stop=6),
        books={k: new_book(10000) for k in ("fixed", "managed")},
        plans={},
        curve=[],
        created="2026-12-02T14:00",
        first="2026-12-03",
    )


def rows():
    return [
        dict(code="600001", name="甲", price=10, sector="设备", signal="正分"),
        dict(code="600002", name="乙", price=20, sector="设备", signal="正分"),
    ]


def values():
    p = pair()
    first = build_block(p, "fixed", rows(), p["first"], None)
    second = build_block(
        p,
        "managed",
        rows(),
        p["first"],
        lambda *_: Allocation(
            reason="保留现金", targets=[dict(code="600002", weight=0.24, reason="费用合适")]
        ),
    )
    assert first["targets"] == {"600001": 300}
    assert second["targets"] == {"600002": 100}
    data = {
        r["code"]: SimpleNamespace(open=r["price"], high=r["price"] + 1, low=r["price"] - 1, volume=100000)
        for r in rows()
    }
    a, b = [match_book(block, data, p["first"]) for block in (first, second)]
    assert a["book"]["fees"] == b["book"]["fees"] == 5
    assert b["book"]["cash"] > a["book"]["cash"]
    assert p["books"]["fixed"]["cash"] == 10000
    assert match_book(first, {}, p["first"])["events"][0]["action"] == "未成交"
    return p, a, b


def test_invalid_model_output_or_timeout_preserves_risk_exit():
    p, a, b = values()
    p["books"]["managed"] = deepcopy(b["book"])
    p["books"]["managed"]["positions"]["600002"]["mark"] = 18
    decision = lambda *_: Allocation(
        reason="不应通过", targets=[dict(code="600002", weight=0.3, reason="错误")]
    )
    block = build_block(p, "managed", rows(), "2026-12-04", decision)
    assert block["state"] == "降级"
    assert [(o["side"], o["note"]) for o in block["orders"]] == [("SELL", "收盘触及止损")]


def test_close_attributes_difference_and_never_replays_missed_open(monkeypatch, tmp_path):
    import finscope_market_data.paper.alpha_pair as module

    p, a, b = values()
    p["books"] = {"fixed": a["book"], "managed": b["book"]}
    p["plans"][p["first"]] = {"execution": {"fixed": a, "managed": b}}
    dates = ["2026-12-02", "2026-12-03", "2026-12-04"]
    panel = SimpleNamespace(
        days=dates,
        index={d: dict(close=100) for d in dates},
        prices={d: {r["code"]: SimpleNamespace(close=r["price"] + 1) for r in rows()} for d in dates},
    )
    monkeypatch.setattr(module, "Panel", lambda *_: panel)
    raw = SimpleNamespace(close=lambda code, day: None if day == dates[-1] else 13)
    monkeypatch.setattr(module, "RawTape", lambda *_: raw)
    close(tmp_path, p, dates[-1])
    assert p["books"]["fixed"]["positions"]["600001"]["mark"] == 13
    assert p["curve"][-1]["fixedStale"] == ["600001"]
    assert p["plans"][dates[-1]]["status"].startswith("漏跑")
    for r in p["curve"]:
        assert abs(sum(r["contributions"].values()) - r["change"]) < 0.02
    close(tmp_path, p, dates[-1])
    assert len(p["curve"]) == 2


def test_12_months_not_annualized_short_sample():
    p = pair()
    p["indexBase"] = 100
    assert rolling(p, dict(day="2026-12-03")) is None
    assert rolling(p, dict(day="2027-12-02", fixed=10000, managed=15000, index=100)) == {
        "fixed": 0,
        "managed": 50,
    }


def test_same_signals_and_costs_different_positions():
    values()


def test_open_is_idempotent_and_never_fills_after_cutoff(monkeypatch, tmp_path):
    import asyncio
    from finscope_market_data.paper import alpha_pair as m

    p = pair()
    day = p["first"]
    r = rows()
    b = build_block(p, "fixed", r, day, None)
    p["plans"][day] = dict(arms={k: b for k in ("managed", "fixed")})
    now = m.datetime.fromisoformat(day + "T09:36:00+08:00")

    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return now

    class Feed:
        calls = 0

        async def panel(self, codes):
            self.calls += 1
            return {
                "600001": [
                    SimpleNamespace(
                        observed_at=now.replace(minute=35), open=10, low=9, high=11, volume=100000
                    )
                ]
            }

    feed = Feed()
    monkeypatch.setattr(m, "datetime", Clock)
    asyncio.run(m.opening(tmp_path, p, feed, now.replace(minute=40)))
    assert feed.calls == 0
    asyncio.run(m.opening(tmp_path, p, feed, now))
    asyncio.run(m.opening(tmp_path, p, feed, now))
    assert feed.calls == 1
    assert p["books"]["managed"]["fills"] == p["books"]["fixed"]["fills"] == 1
