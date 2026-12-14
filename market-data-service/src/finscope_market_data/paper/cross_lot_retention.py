"""Optional opening rule for unchanged positions. Never allocate sale proceeds twice."""
from datetime import date

from ..forecast.trading_calendar import next_session
from .engine import (
    COMMISSION_RATE,
    MIN_COMMISSION,
    SELL_TAX,
    SLIPPAGE,
    money,
    sellable_shares,
)

RULE = "KEEP_LOTS_V1"


def freeze(plan, policy, weights, held, day):
    # Evaluate the final weights, including any pool exclusions and exposure cuts.
    if plan.openingPolicy != RULE:
        return
    positions = {code: {"shares": p["shares"], "close": p["price"], "weight": p["weight"], "target": weights[code]}
                 for code, p in held.items() if code in weights and not p["stale"]}
    if positions:
        policy["lotRetention"] = {"rule": RULE, "day": day, "exposure": plan.exposure, "positions": positions}


def resources(book, held, targets, openings):
    """Reserve every buy with slippage and fees even if every other sale fails."""
    invested = sum(q * openings[c] for c, q in held.items())
    equity = invested + book["cash"] + book.get("dividendReceivable", 0.)
    purchases = costs = 0.
    for code in sorted(held.keys() | targets.keys()):
        delta = targets.get(code, 0) - held.get(code, 0)
        if not delta:
            continue
        price = openings[code]
        gross = money(abs(delta) * round(price * (1 + SLIPPAGE if delta > 0 else 1 - SLIPPAGE), 4))
        fee = money(max(MIN_COMMISSION, gross * COMMISSION_RATE) + (gross * SELL_TAX if delta < 0 else 0.))
        costs += fee + abs(gross - abs(delta) * price)
        if delta > 0:
            purchases += delta * price
    return equity - costs, invested + purchases, book["cash"] - purchases - costs


def blocked(policy, frozen, code, entry, before, after, opening, available, budget):
    if abs(entry["target"] - entry["weight"]) > 1e-10:
        return "收盘目标已调整"
    if (policy.get("profitReductions", {}).get(code) or policy.get("entryCap", [None])[0] == code
            or policy.get("sizing", {}).get("scale", 1.) < 1 or policy.get("marginalBudget")):
        return "保留原风控约束"
    if before != entry["shares"] or before - after > available:
        return "持股变化或可售不足"
    if (before - after) * opening * COMMISSION_RATE >= MIN_COMMISSION:
        return "按比例计佣已达最低佣金"
    if budget is None:
        return "组合开盘报价不全"
    equity, invested, cash = budget
    if before * opening > equity * policy["maxWeight"] + 1e-8:
        return "超过单股上限"
    if cash < -1e-8:
        return "现有现金不足以覆盖买单及费用"
    if invested > equity * frozen["exposure"] + 1e-8:
        return "其他卖单未成交时可能超出总仓位上限"
    return None


def apply(book, weights, held, targets, openings, day):
    policy = book.get("crossAllocation") or {}
    frozen = policy.get("lotRetention")
    if not frozen or frozen["rule"] != RULE or next_session(date.fromisoformat(frozen["day"])) != day.date():
        return []
    # Reserve against the unmodified requests so the order of symbols cannot change a decision.
    budget = None
    if (held.keys() | weights.keys()) <= openings.keys():
        budget = resources(book, held, targets, openings)
    audit = []
    for code, entry in sorted(frozen["positions"].items()):
        before, after = held.get(code, 0), targets.get(code, 0)
        if not 0 < after < before or entry["target"] != weights.get(code):
            continue
        available = sellable_shares(book["positions"][code], str(day.date()))
        opening = openings[code]
        reason = blocked(policy, frozen, code, entry, before, after, opening, available, budget)
        if not reason:
            targets[code] = before
        audit.append({"day": str(day.date()), "decision": frozen["day"], "code": code, "close": entry["close"],
                          "weight": entry["weight"], "target": entry["target"], "opening": opening, "before": before,
                          "planned": before - after, "retained": not reason, "reason": reason or "权重未变，保留原股数"})
    return audit
