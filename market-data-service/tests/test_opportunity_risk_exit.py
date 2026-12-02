from datetime import datetime
from types import SimpleNamespace
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.opportunity_runtime import simulate_bar
from finscope_market_data.paper.alpha_daily import ZONE


def test_partial_sell_and_tplusone_survive_scan_failure_and_price_recovery():
    code = "000001"
    state = dict(
        book=new_book(5000),
        curve=[],
        pending=[],
        events=[
            dict(code=code, side="SELL", action="成交", available="2026-12-02T09:35:00")
        ],
    )
    state["book"]["positions"][code] = dict(
        mark=10,
        cost=3000,
        entry=10,
        start=0,
        sector="银行",
        name="样本",
        lots=[["2026-12-01", 200], ["2026-12-02", 100]],
    )
    frame = dict(rows=[], asOf="2026-12-01", created="2026-12-01T20:00:00+08:00")

    def run(day, minute, price):
        now = datetime(2026, 12, day, 10, minute, tzinfo=ZONE)
        bar = SimpleNamespace(
            observed_at=now,
            open=price,
            close=price,
            low=price - 0.1,
            high=price + 0.1,
            volume=2000,
        )
        simulate_bar("A07", state, frame, {code: [bar]}, now, None, allow_entries=False)

    run(2, 0, 9)
    assert state["pending"][0]["maxShares"] == 200
    run(2, 5, 10)
    run(2, 5, 10)
    assert len(state["pending"]) == 1 and state["book"]["fills"] == 1
    run(2, 10, 10)
    assert not state["pending"] and state["book"]["positions"][code]["lots"] == [
        ["2026-12-02", 100]
    ]
    run(3, 0, 10)
    run(3, 5, 10)
    assert (
        not state["book"]["positions"]
        and not state["riskExits"]
        and state["book"]["fills"] == 3
    )
