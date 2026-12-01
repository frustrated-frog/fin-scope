"""Size a close decision from its frozen inputs, including read-only budget trials."""

from collections import defaultdict

from ..portfolio_allocation import (
    AllocationPolicy,
    AllocationUnavailable,
    rebalance_weights,
)
from . import portfolio_factor_model as factors
from .engine import money
from .portfolio_plan import bounded_weights, size_plan


def breaches(weights, estimate, sectors, q):
    industry = defaultdict(float)
    for c, w in weights.items():
        industry[sectors[c]] += w
    checks = (
        ("单股上限", max(weights.values(), default=0), q.stockCap),
        *(
            (sector + "行业上限", w, q.industry_limit(sector))
            for sector, w in industry.items()
        ),
        ("年化风险预算", estimate["vol"], q.riskCap),
        (
            "动量暴露上限",
            abs(estimate["momentum"]) if estimate["momentum"] is not None else None,
            q.momentumCap,
        ),
    )
    return [
        label
        for label, value, cap in checks
        if value is not None and value > cap + 1e-8
    ]


def decide(context, spec):
    q, raw, rows = spec.policy, context["raw"], context["rows"]
    sectors, cov, tilt = context["sectors"], context["covariance"], context["tilt"]
    model, nav, cash = context["model"], context["equity"], context["cash"]
    reasons = defaultdict(list)
    actual = {c: r["shares"] * r["price"] / nav for c, r in rows.items()}

    def estimate(weights):
        return factors.estimate(weights, cov, tilt, model)

    actual_risk = estimate(actual)
    risk = dict(
        day=context["day"],
        window=q.riskDays,
        model=factors.description(model),
        actual=actual_risk,
        desired=None,
        target=None,
    )
    weights, error = bounded_weights(raw, q.method, cov, tilt, sectors, q, reasons)
    hold = False
    if spec.continuous and raw and not error:
        chosen = sorted(raw)
        policy = AllocationPolicy(
            cash=max(0, 1 - sum(weights.values())),
            cap=q.stockCap,
            sectorCap=q.industryCap,
        )
        try:
            values = rebalance_weights(
                [weights[c] for c in chosen],
                [actual[c] for c in chosen],
                [[cov[c][k] for k in chosen] for c in chosen],
                [tilt[c] for c in chosen],
                [sectors[c] for c in chosen],
                policy,
                spec.riskAversion,
                spec.tradePenaltyBps / 10000,
                q.momentumCap,
                industry_caps=q.industryCaps,
            )
            weights = {c: float(max(0, v)) for c, v in zip(chosen, values)}
            vol = estimate(weights)["vol"]
            if vol and vol > q.riskCap:
                weights = {c: w * q.riskCap / vol for c, w in weights.items()}
                for c in chosen:
                    reasons[c].append("年化风险预算")
            hold = (
                actual_risk["vol"] is not None
                and actual_risk["momentum"] is not None
                and sum(actual.values()) <= sum(raw.values()) + 1e-8
                and not breaches(actual, actual_risk, sectors, q)
                and all(c in raw or not w for c, w in actual.items())
                and all(
                    abs(w - weights.get(c, 0)) <= spec.noTradeBand
                    for c, w in actual.items()
                )
            )
        except AllocationUnavailable as exc:
            error = str(exc)
    if not error:
        risk["desired"] = estimate(weights)
    targets, charges, remaining = size_plan(
        rows, weights, error or hold, cash, nav, q, reasons
    )
    fees = money(sum(charges.values()))
    sized = {c: n * rows[c]["price"] / (nav - fees) for c, n in targets.items()}
    risk["target"] = estimate(sized)
    result = {}
    for c, n in targets.items():
        result[c] = dict(
            sector=sectors[c],
            currentShares=rows[c]["shares"],
            currentWeight=actual[c],
            shares=n,
            weight=weights.get(c, 0) if not error else None,
            sizedWeight=sized[c],
            estimate=charges[c],
            reasons=reasons[c] + (["免交易区间"] if hold else []),
        )
    reason = "维持当前持仓"
    if hold:
        reason = "权重偏差在免交易区间内，维持当前持仓"
    elif any(n != rows[c]["shares"] for c, n in targets.items()):
        reason = "已生成下一交易日委托"
    elif not rows:
        reason = "策略目标为现金"
    return dict(
        risk=risk,
        targets=result,
        blocked=error,
        reason=error or reason,
        cost=fees,
        cashBefore=cash,
        cash=remaining,
        equity=nav,
        breaches=breaches(sized, risk["target"], sectors, q),
    )
