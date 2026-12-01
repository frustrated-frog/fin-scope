from types import SimpleNamespace

import pytest

from finscope_market_data.paper.desk_replay import StudyQuery, execution, market, replay


def source():
    times = [
        "2026-10-08T" + clock + ":00+08:00"
        for clock in ("10:15", "10:20", "10:25", "10:30", "15:00")
    ]
    bar = SimpleNamespace(
        open=10,
        high=10.2,
        low=9.9,
        close=10,
        volume=2000,
        amount=20000,
        estimated=False,
        actions=[],
    )
    at = times[0]
    return dict(
        version=1,
        feeLimit=0,
        frames={t: {"A": bar} for t in times},
        history=dict(
            decisions=[dict(at=at, targets={"A": 1.0})],
            plans=[dict(at=at, expires=times[-1], legs={})],
            trades=[
                dict(
                    at=at,
                    available=at.replace("15:00", "15:03"),
                    planAt=at,
                    code="A",
                    side="BUY",
                    action="信号",
                    maxShares=400,
                )
            ],
            universeTimeline=[
                dict(at=at, codes=["A"]),
                dict(at="2026-10-09T09:35", codes=["B"]),
            ],
        ),
    )


def test_sleeves_share_bar_liquidity_and_cash_reconciles():
    s = source()
    report = replay(
        [s, dict(s, version=2)], [5000, 5000], StudyQuery(mode="master", version=1)
    )
    assert sum(r["filled"] for r in report["holdings"]) == 300
    assert report["equity"] == pytest.approx(
        sum(r["value"] for r in report["holdings"])
        + sum(r["cash"] for r in report["sleeves"])
    )
    assert report["gross"] == pytest.approx(0.0)
    assert report["net"] < 0.0


def test_quantity_is_resized_from_weights_and_order_uses_next_eligible_open():
    s = source()
    q = StudyQuery(mode="capacity", version=1)
    small, big = [replay([s], [cash], q) for cash in (10000, 100000)]
    assert big["holdings"][0]["requested"] == 10 * small["holdings"][0]["requested"]
    assert big["completion"] < small["completion"]
    cases = execution(s, q)["cases"]
    assert all(c["path"][0]["at"][11:16] == "10:25" for c in cases)
    assert all(c["done"] <= 300 and c["fees"] > 0 for c in cases)


def test_historical_universe_respects_date_and_missing_return():
    s = source()
    result = market(s, StudyQuery(mode="market", version=1))
    assert [r["code"] for r in result["rows"]] == ["A"]
    assert result["rows"][0]["change"] is None


def test_unobserved_scheduled_bars_do_not_extend_the_execution_deadline():
    sample = source()
    q = StudyQuery(mode="execution", version=1, slots=2)
    del sample["frames"]["2026-10-08T10:25:00+08:00"]
    trial = execution(sample, q)["cases"][0]
    assert trial["path"][0]["filled"] == 0
    assert trial["path"][-1]["at"][11:16] == "10:30"
    assert trial["done"] == 100


def test_capital_too_small_for_one_lot_is_distinct_from_unfilled_orders():
    report = replay([source()], [500], StudyQuery(mode="capacity", version=1))
    assert report["completion"] is None
    assert report["holdings"][0]["belowLot"] == 1
    assert report["holdings"][0]["requested"] == 0


def test_skipped_selection_does_not_cancel_outstanding_target():
    sample = source()
    baseline = replay([sample], [10000], StudyQuery(mode="capacity", version=1))
    sample["history"]["decisions"].append(
        dict(at=list(sample["frames"])[2], targets={}, skipped="覆盖不足")
    )
    assert replay([sample], [10000], StudyQuery(mode="capacity", version=1)) == baseline


def test_pov_sizes_order_from_last_completed_slot():
    sample = source()
    frames = sample["frames"]
    updated = dict(vars(frames[list(frames)[1]]["A"]), volume=8000)
    frames[list(frames)[1]] = {"A": SimpleNamespace(**updated)}
    result = execution(sample, StudyQuery(mode="execution", version=1, slots=1))
    pov = next(c for c in result["cases"] if c["method"] == "POV")
    assert pov["path"][0]["sent"] == 400
    assert pov["done"] == 100


def test_vwap_freezes_only_complete_past_volume_curves():
    from finscope_market_data.paper.order_execution import scheduled_quantity, volume_profile

    days = {"01": [100, 300], "02": [2, 6], "03": [999], "04": [900, 100]}
    curve, count = volume_profile(days, ["09:35", "09:40"], "03", 0, 2)
    assert curve == [0.25, 0.75] and count == 2
    assert scheduled_quantity("VWAP", 800, 0, 100, 1, 2, 1234, 0.05, curve) == 200
    assert scheduled_quantity("VWAP", 800, 100, 100, 2, 2, 1234, 0.05, curve) == 700
    assert scheduled_quantity("VWAP", 800, 0, 100, 1, 2, None, 0.05, None) == 400
