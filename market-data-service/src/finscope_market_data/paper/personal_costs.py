"""Reconcile private account fees against filled orders, including orders in earlier archives."""
from math import isfinite

from . import forward_attribution
from .engine import COMMISSION_RATE, MIN_COMMISSION, money

# A research threshold only. The matcher still charges the frozen simulation rates.
MICRO_RATE = .005
CATEGORIES = ("ENTRY", "ADD", "TRIM", "EXIT")


def category(side, shares, after):
    if side == "BUY" and after >= shares:
        return "ENTRY" if after == shares else "ADD"
    if side == "SELL" and after >= 0:
        return "EXIT" if after == 0 else "TRIM"
    raise ValueError("成交股数与持仓不符")


def minimum(event):
    # The matcher rounds tax and combined fees separately. Their difference can be 4.99 or 5.01.
    gross = money(event["price"] * event["quantity"])
    return gross * COMMISSION_RATE < MIN_COMMISSION


def counter():
    return dict(fills=0, minimum=0, amount=0., commission=0., tax=0., premium=0., slippage=0., micro=0)


def costs(fills, positions, expected):
    """Reverse same-day fills from marked quantities. No made-up tax or unobserved prices."""
    groups = {key: counter() for key in CATEGORIES}
    total = counter()
    balances = dict(positions)
    for day, event in reversed(fills):
        key = (day, event["code"])
        if (key not in balances or not forward_attribution.has_execution_terms(event)
                or event.get("executionOpen") is None or event.get("fee") is None
                or event.get("stampTax") is None and event["side"] == "SELL"):
            raise ValueError("成交、持仓或费用明细不完整")
        qty, price = event["quantity"], event["price"]
        kind = category(event["side"], qty, balances[key])
        sign = 1 if event["side"] == "BUY" else -1
        balances[key] -= sign * qty
        gross = money(price * qty)
        tax = event.get("stampTax", 0.)
        commission = money(event["fee"] - tax)
        premium = money(max(0., commission - money(gross * COMMISSION_RATE)))
        impact = money(sign * (price - event["executionOpen"]) * qty)
        if not all(isfinite(v) for v in (gross, tax, commission, impact)) or gross <= 0 or min(commission, tax) < 0:
            raise ValueError("成交金额或费用无效")
        for row in (groups[kind], total):
            row["fills"] += 1
            row["amount"] += gross
            row["commission"] += commission
            row["tax"] += tax
            row["slippage"] += impact
            row["premium"] += premium
            row["minimum"] += int(minimum(event))
            row["micro"] += int(kind in ("ADD", "TRIM") and commission >= gross * MICRO_RATE)
    for row in [*groups.values(), total]:
        for field in ("amount", "commission", "tax", "slippage", "premium"):
            row[field] = money(row[field])
        row["fees"] = money(row["tax"] + row["commission"])
        row["rate"] = row["fees"] / row["amount"] if row["amount"] else None
    if total["fees"] != money(expected):
        raise ValueError("累计税费未与账本核平")
    return dict(total=total, groups=groups, microRate=MICRO_RATE)


def historical(sample, control=False):
    arm, orders, review = ("control", "controlOrders", "controlReview") if control else ("strategy", "orders", "tradeReview")
    try:
        quantities = {(day, t["code"]): shares for t in sample[review]["trades"] for day, _, shares in t["path"]}
        fills = [(e["at"][:10], e) for e in sample[orders] if e["action"] == "成交"]
        if len(fills) != sample[arm]["fills"]:
            raise ValueError("成交笔数与账本不符")
        summary = costs(fills, quantities, sample[arm]["fees"])
        return dict(summary, concentration=sample.get("concentration", {}).get(arm))
    except (KeyError, TypeError, ValueError) as err:
        return {"reason": str(err) if isinstance(err, ValueError) else "旧档案缺少逐笔成交或持仓路径"}


def concentration(closes):
    """Use security value / equity, not normalized weights within the invested portion."""
    if not closes:
        return None
    peak, peak_day, peak_code = 0., None, None
    largest = []
    for point in closes:
        if point.get("stale") or point.get("unresolvedActions") or not point.get("equity") or "positionValues" not in point:
            return None
        weight, code = max(((value / point["equity"], c) for c, value in point["positionValues"].items()),
                           default=(0., None))
        largest.append(weight)
        if weight > peak:
            peak, peak_day, peak_code = weight, point["at"][:10], code
    return dict(peak=peak, day=peak_day, code=peak_code, mean=sum(largest) / len(largest))


def forward(points, closes, fees):
    # Opening fills have a post-match holdings map. A missing code after a sale denotes an exit.
    quantities, fills = {}, []
    for p in points:
        for event in p["events"]:
            if event["action"] != "成交":
                continue
            if not isinstance(p.get("holdings"), dict):
                return {"reason": "成交时点缺少持仓股数"}
            quantities[p["at"], event["code"]] = p["holdings"].get(event["code"], 0)
            fills.append((p["at"], event))
    try:
        summary = costs(fills, quantities, fees)
    except (ValueError, TypeError) as err:
        return {"reason": str(err) if isinstance(err, ValueError) else "逐笔费用记录不完整"}
    return dict(summary, concentration=concentration(closes))
