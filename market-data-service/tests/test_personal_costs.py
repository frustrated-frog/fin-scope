from finscope_market_data.paper import personal_costs as costs, personal_feedback

DAY = "2026-12-15"
CODE = "600001"


def event(side="BUY", price=10., tax=0.):
    return dict(at=DAY + "T09:35", action="成交", side=side, code=CODE, price=price,
                executionOpen=10., quantity=100, fee=5 + tax, stampTax=tax)


def test_reverse_fills_separate_initial_exit_and_micro_in_both_legs():
    orders = [event(), event(), event("SELL", 9.99, .50), event("SELL", 9.99, .50), dict(action="未成交")]
    review = dict(trades=[dict(code=CODE, path=[[DAY, -23., 0]])])
    leg = dict(fills=4, fees=21.)
    sample = dict(orders=orders, controlOrders=[], strategy=leg, control=dict(fills=0, fees=0.),
                  tradeReview=review, controlReview=dict(trades=[]))
    result = costs.historical(sample)
    assert [g["fills"] for g in result["groups"].values()] == [1] * 4
    assert [g["micro"] for g in result["groups"].values()] == [0, 1, 1, 0]
    assert result["total"] == dict(fills=4, minimum=4, amount=3998., commission=20., tax=1., premium=18.8,
                                   slippage=2., fees=21., rate=21 / 3998, micro=2)
    assert costs.historical(sample, True)["total"]["rate"] is None
    leg["fees"] += .01
    assert "核平" in costs.historical(sample)["reason"]
    del orders[2]["stampTax"]
    assert "不完整" in costs.historical(sample)["reason"]


def test_forward_uses_opening_holdings_and_closing_equity_and_excludes_unfilled():
    close = dict(at=DAY, equity=10000, positionValues={CODE: 2200, "600002": 600})
    point = dict(at=DAY, events=[event(price=10.01), dict(action="撤单")], holdings={CODE: 200})
    summary = costs.forward([point], [close], 5)
    assert summary["groups"]["ADD"]["micro"] == 0
    assert summary["concentration"] == dict(peak=.22, day=DAY, code=CODE, mean=.22)
    assert costs.concentration([dict(close, stale=[CODE])]) is None
    point["holdings"] = {}
    assert "不符" in costs.forward([point], [close], 5)["reason"]
    point["events"] = [event("SELL", tax=.5)]
    assert costs.forward([point], [close], 5.5)["groups"]["EXIT"]["fills"] == 1


def test_feedback_never_recommends_micro_filter_for_initial_entry_alone():
    point = dict(at=DAY, events=[event()], holdings={CODE: 100})
    close = dict(at=DAY, equity=10000, positionValues={CODE: 1000})
    main = dict(net=0, drawdown=0, fills=1, turnover=.1, switchDays=0, fees=5, minimumFees=1, unfilled=0,
                targets=1, missed=0, zeroLots=0, lossCount=0, losers=[])
    row = dict(id=1, job=1, start=DAY, end=DAY, days=1, benchmark=0, verdict="WATCH", excluded=False, main=main)
    for qty, topic in ((100, "DISCOVER"), (200, "COST")):
        point["holdings"][CODE] = qty
        main["costs"] = costs.forward([point], [close], 5)
        brief = personal_feedback.brief([row])
        assert brief["topic"] == topic
        assert brief["samples"][0]["peakWeight"] == .1 and CODE not in str(brief)
