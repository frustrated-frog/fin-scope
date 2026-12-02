import pytest
from finscope_market_data.paper.event_impact import identity, impact
from finscope_market_data.paper.opportunity_distribution import (
    distribution,
    alternatives,
    estimate_opportunity,
)
from finscope_market_data.paper.opportunity_terminal import event_page
from finscope_market_data.paper.alpha_daily import save


def disclosure(i, title, day, issuer="000001"):
    return dict(
        id=i,
        code=issuer,
        name="测试",
        title=title,
        at=day + "T09:35",
        excerpt="",
        kind="合同订单",
    )


def test_issuer_event_identity_preserves_provenance_and_separate_projects(tmp_path):
    a = disclosure("a", "测试中标第一工业园区铁路工程采购项目", "2026-10-01")
    b = dict(a, id="b", at="2026-10-02T09:35")
    c = disclosure("c", "测试中标第二工业园区办公楼采购项目", "2026-10-02")
    d = dict(a, code="000002")
    groups = identity([b, c, d, a])
    assert len(groups) == 3
    assert [r["id"] for r in next(g for g in groups if g["first"] == a)["reports"]] == [
        "a",
        "b",
    ]
    save(tmp_path / "event-economic-cases.json", dict(items=[a, c, d]))
    save(tmp_path / "alpha-event-population.json", dict(items=[a, b, c, d]))
    assert event_page(tmp_path, 1, None, "000001", True)["total"] == 2
    assert event_page(tmp_path, 1, None, "000001")["total"] == 3


def test_profit_scenario_uses_known_accounts_and_requires_attributable_share_and_term():
    accounts = [
        dict(year=y, profit=profit, sales=1000, available=f"{y + 1}-03-10T23:59:59")
        for y, profit in [(2023, 80), (2024, 120), (2025, 500)]
    ]
    e = dict(
        kind="合同订单", title="全资子公司中标", orderAmount=200, excerpt="工期为2年"
    )
    r = impact(e, accounts, "2026-03-10")
    assert r["normalProfit"] == 100 and r["period"] == 2024
    assert r["projectedProfit"] == 24 and r["annualImpact"] == pytest.approx(0.12)
    assert (
        impact(dict(e, title="联合体中标"), accounts, "2026-03-10")["projectedProfit"]
        is None
    )
    assert (
        impact(dict(e, excerpt="期限未定"), accounts, "2026-03-10")["annualImpact"]
        is None
    )
    assert (
        impact(dict(e, title="美元订单"), accounts, "2026-03-10")["orderAmount"] is None
    )


def test_distribution_and_alternative_use_net_cash_and_gross_continuation():
    d = distribution([-0.09] + [0.02] * 9, 0.01)
    assert (
        d["win"] == 0.9
        and d["payoff"] == pytest.approx(0.1)
        and d["downside"] == pytest.approx(-0.001)
    )
    assert distribution([0.3] * 9, 0.01)["net"] is None
    rows = [
        dict(code=c, name=c, price=10, estimate=dict(net=x, cost=0.01))
        for c, x in [("old", 0.015), ("new", 0.04)]
    ]
    alternatives(rows, {"old": {"lots": [["2026-10-01", 100]]}})
    assert rows[1]["cashEdge"] == 0.04 and rows[1]["versusHoldings"][0][
        "delta"
    ] == pytest.approx(0.015)


def test_event_estimate_excludes_future_related_same_issuer_and_other_types():
    current = dict(id="now", kind="合同订单", code="own", impact={})
    r = dict(
        code="peer",
        kind="合同订单",
        at="2026-10-01",
        reports=[dict(id="else")],
        impact={},
        outcome=dict(gross=0.1, mature="2026-10-08"),
    )
    bad = [
        dict(r, code="own"),
        dict(r, reports=[dict(id="now")]),
        dict(r, kind="监管批准"),
        dict(r, outcome=dict(gross=1, mature="2026-11-01")),
    ]
    est = estimate_opportunity(
        dict(economicCases=[r] * 10 + bad), "A07", {}, [current], "2026-10-09", 0.01
    )
    assert est["net"] == pytest.approx(0.09) and est["samples"] == 10
