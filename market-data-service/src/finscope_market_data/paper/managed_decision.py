"""Size a close decision from its frozen inputs, including read-only budget trials."""

from collections import defaultdict

from ..portfolio_allocation import (
    AllocationPolicy,
    AllocationUnavailable,
    rebalance_weights,
)
from . import portfolio_factor_model as factors, investment_mandate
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
        model=factors.description(model, cov, actual, raw),
        actual=actual_risk,
        desired=None,
        target=None,
    )
    weights, error = bounded_weights(raw, q.method, cov, tilt, sectors, q, reasons)
    def constrain(target):
        for member, bound in context.get("memberLimits", {}).items():
            parts = bound["fractions"]
            used = sum(w*parts.get(c, 0.) for c, w in target.items())
            if used > bound["limit"] + 1e-10:
                for c in target:
                    if parts.get(c):
                        target[c] *= bound["limit"]/used
                        reasons[c].append(f"策略 #{member} 资本上限")
    if not error:
        constrain(weights)
    hold = False
    if spec.investment:
        risk.update(forecast=context.get("forecast"), objective=spec.investment.objective,
                    costModel=spec.investment.costs, actualBreaches=breaches(actual, actual_risk, sectors, q))
    if spec.investment and not error:
        try:
            weights, stages = investment_mandate.optimize(context, spec, weights, actual)
            risk["stages"] = stages
        except AllocationUnavailable as exc:
            error = str(exc)
    elif spec.continuous and raw and not error:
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
        constrain(weights)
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


def check_purchase(book, marks, code, quantity, price, fee, model, q):
    """Approve the executable lot against actual positions after any earlier sells."""
    from .order_execution import equity, shares
    from . import portfolio_evaluation as ev

    if not model:
        return None  # Outstanding parents from before intraday budgets retain their original approval.
    nav = equity(book, marks)
    values = {c: shares(book, c) * marks[c] for c in book["positions"]}
    after_nav = nav - fee + quantity * (marks[code] - price)
    if min(nav, after_nav) <= 0:
        return "组合可用权益不足"
    before = {c: v / nav for c, v in values.items()}
    values[code] = values.get(code, 0) + quantity * marks[code]
    after = {c: v / after_nav for c, v in values.items()}

    def limits(weights):
        estimate = ev.risk(weights, model["covariance"], model["tilt"])
        sector = model["sectors"][code]
        return (
            ("单股权重", weights.get(code, 0), q.stockCap),
            ("行业权重", sum(w for c, w in weights.items() if model["sectors"].get(c) == sector), q.industry_limit(sector)),
            ("年化波动", estimate["vol"], q.riskCap),
            ("动量暴露", abs(estimate["momentum"]) if estimate["momentum"] is not None else None, q.momentumCap),
        )

    for (_, old, _), (label, value, limit) in zip(limits(before), limits(after)):
        if value is None:
            return "缺少实际持仓的" + label + "估计"
        if value > limit + 1e-8 and (old is None or value > old + 1e-8):
            return "买入将增加超预算的" + label
    return None
