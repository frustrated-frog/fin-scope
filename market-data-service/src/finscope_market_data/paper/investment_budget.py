"""Price discretionary changes against holding the current book. Hard exits stay in the risk engine."""
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE, money
from .portfolio_math import portfolio_risk


def risk_of(weights, histories, recipe, *, cap=False):
    chosen = [c for c, w in weights.items() if w > 0]
    if not chosen:
        return weights, dict(annualVol=0., days=0, contributions={}, scale=1.)
    if any(c not in histories for c in chosen):
        return weights, dict(unavailable=True, days=0)
    rows = {c: [dict(dailyWindow=getattr(histories[c][-1], "dailyWindow", ()))] for c in chosen}
    # Fixed weights: evaluate the covariance; never run the optimizer a second time.
    cfg = dict(riskWindow=recipe.riskWindow, allocation="FIXED", targetVol=recipe.targetVol if cap else 0.)
    scaled, risk = portfolio_risk(chosen, rows, cfg, weights)
    return {**weights, **scaled}, risk


def current_weights(book):
    return {c: sum(q for _, q in pos["lots"]) * pos["price"] / book["equity"]
            for c, pos in book["positions"].items() if book["equity"] > 0}


def target_shares(code, weight, equity, price):
    lot = 200 if code.startswith(("688", "689")) else 100
    return int(equity * weight / price + 1e-9) // lot * lot if weight else 0


def compare(book, proposed, signals, histories):
    changes = []
    for code in sorted(proposed.keys() | book["positions"].keys()):
        shares = sum(q for _, q in book["positions"].get(code, {}).get("lots", []))
        price = book["marks"].get(code)
        if not price:
            continue
        target = target_shares(code, proposed.get(code, 0.), book["equity"], price)
        gap = target - shares
        if not gap:
            continue
        value = gap * price
        cost = max(MIN_COMMISSION, abs(value) * COMMISSION_RATE) + abs(value) * (SLIPPAGE + (SELL_TAX if gap < 0 else 0))
        estimate = (signals.get(code) or {}).get("expectedReturn")
        changes.append(dict(code=code, delta=gap, notional=money(value), cost=money(cost),
                            gain=money(value * estimate) if estimate is not None and code in histories else None))
    total_cost = money(sum(c["cost"] for c in changes))
    gain = money(sum(c["gain"] for c in changes)) if all(c["gain"] is not None for c in changes) else None
    return dict(changes=changes, cost=total_cost, gain=gain, net=money(gain-total_cost) if gain is not None else None)


def approve(book, proposal, signals, histories, recipe, ceilings=None):
    weights, risk = risk_of(proposal, histories, recipe, cap=True)
    economics = compare(book, weights, signals, histories)
    reason = None
    if risk.get("unavailable") and recipe.targetVol:
        reason = "风险样本不足，暂停增加敞口"
    elif economics["net"] is None:
        reason = "调仓涉及缺少三日条件收益估计的股票，暂缓新增仓位"
    elif economics["net"] <= 0 and economics["changes"]:
        reason = "预计三日增量收益不足以覆盖本次调仓成本"
    if reason:
        current = current_weights(book)
        # With a proposed rotation, compare to retaining eligible incumbents.
        # Pure de-risking and departures from the rule universe still go through.
        rotating = any(c["delta"] > 0 for c in economics["changes"])
        retain = ceilings if rotating and ceilings is not None else weights
        held = {c: min(w, current.get(c, 0.)) for c, w in retain.items()}
        gross = sum(held.values())
        scale = min(1., sum(weights.values()) / gross) if gross else 1.
        weights = {c: w * scale for c, w in held.items()}
        weights, risk = risk_of(weights, histories, recipe, cap=True)
    return weights, risk, dict(**economics, reason=reason)
