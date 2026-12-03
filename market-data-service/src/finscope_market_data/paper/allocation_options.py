"""Size alternative trades against the same marked book and the same dated forecast."""
from datetime import datetime

from ..forecast.trading_calendar import next_session
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE, money, position_details
from .investment_budget import risk_of, target_shares


def remaining_sessions(at, expires):
    if not expires:
        return 0.
    end = datetime.fromisoformat(expires)
    day, minutes = at.date(), 0
    while day and day <= end.date():
        for start, stop in ((570, 690), (780, 900)):
            first = max(start, at.hour * 60 + at.minute) if day == at.date() else start
            last = min(stop, end.hour * 60 + end.minute) if day == end.date() else stop
            minutes += max(0, last - first)
        day = next_session(day)
    return minutes / 240


def quote_cost(delta, price, cost_scale=1.):
    turnover = abs(delta) * price
    slippage = turnover * SLIPPAGE
    value = turnover + (slippage if delta > 0 else -slippage)
    commission = max(MIN_COMMISSION, value * COMMISSION_RATE)
    tax = value * SELL_TAX if delta < 0 else 0.
    return commission * cost_scale, tax * cost_scale, slippage * cost_scale


def remaining_return(signal, price, references, at):
    if not signal or signal["expectedReturn"] is None:
        return None
    # At issue the next open is not known. At subsequent decisions use only an observed reference.
    ref = signal["formationPrice"] if signal["at"] == at.isoformat() else references.get(signal["id"])
    return ref * (1 + signal["expectedReturn"]) / price - 1 if ref and price else None


def build(book, ceilings, signals, histories, recipe, at, references, *, risk_aversion=3., cost_scale=1., require_positive_edge=True):
    positions = position_details(book, at)
    before = {c: p["shares"] for c,p in positions.items()}
    equity, marks = book["equity"], book["marks"]
    codes = sorted(ceilings.keys() | before.keys())
    base_weights = {c: q * marks[c] / equity for c,q in before.items()}
    base_vol = risk_of(base_weights, histories, recipe)[1].get("annualVol")
    dates = {s["expires"] for s in signals.values()}
    horizon = remaining_sessions(at, next(iter(dates))) if len(dates) == 1 else 0.
    result = []
    for key, fraction in (("HOLD", 0.), ("PARTIAL", .5), ("FULL", 1.)):
        targets, limits, changes = dict(before), {}, []
        cash = book["cash"]
        deltas = {}
        for c in codes:
            shares, price = before.get(c, 0), marks.get(c)
            if not price or not fraction:
                continue
            lot = 200 if c.startswith(("688", "689")) else 100
            goal = target_shares(c, ceilings.get(c, 0.), equity, price)
            if goal == 0 and not shares and ceilings.get(c, 0.) > 0:
                limits[c] = "规则仓位上限不足一个交易单位"
            gap = goal - shares
            delta = (1 if gap > 0 else -1) * int(abs(gap) * fraction / lot) * lot
            if goal == 0 and fraction == 1:
                delta = -shares
            if delta != gap and not delta:
                limits[c] = "调仓差额不足一个交易单位"
            deltas[c] = delta
        # Sells fund purchases only after all known constraints on those sells are applied.
        for c in sorted(deltas, key=lambda c: (deltas[c] >= 0, -signals.get(c, {}).get("score", 0.), c)):
            delta, price = deltas[c], marks[c]
            if not delta:
                continue
            bars = histories.get(c)
            if not bars or bars[-1].observed_at != at or not bars[-1].volume or bars[-1].high == bars[-1].low or getattr(bars[-1], "estimated_volume", False):
                limits[c] = "缺少可核验的可成交行情"
                continue
            shares = before.get(c, 0)
            if delta < 0 and -delta > positions[c]["sellable"]:
                limits[c] = "T+1 限制可卖数量"
                delta = -positions[c]["sellable"]
            if delta > 0:
                lot = 200 if c.startswith(("688", "689")) else 100
                invested = sum(q * marks[k] for k,q in targets.items())
                room = max(0., equity * recipe.exposure - invested)
                capacity = min(int((room + 1e-7) / price / lot), int(cash / (price * (1 + SLIPPAGE)) / lot)) * lot
                if not shares and sum(q > 0 for q in targets.values()) >= recipe.holdings:
                    capacity = 0
                qty = min(delta, capacity)
                if qty and qty * price + sum(quote_cost(qty, price, cost_scale)) > cash:
                    qty -= lot
                if qty < delta:
                    limits[c] = "现金、总仓位或持股数限制"
                delta = qty
            if not delta:
                continue
            commission, tax, slip = quote_cost(delta, price, cost_scale)
            if recipe.maxFeeBps and (commission + tax) * 10000 > recipe.maxFeeBps * abs(delta) * price:
                limits[c] = "预计费率超过策略上限"
                continue
            gain = remaining_return(signals.get(c), price, references, at)
            changes.append(dict(code=c, delta=delta, gain=money(delta * price * gain) if gain is not None else None,
                                commission=money(commission), stampTax=money(tax), slippage=money(slip)))
            cash -= delta * price + commission + tax + slip
            targets[c] = shares + delta
        weights = {c: q * marks[c] / equity for c,q in targets.items()}
        vol = risk_of(weights, histories, recipe)[1].get("annualVol")
        fees = {k: money(sum(row[k] for row in changes)) for k in ("commission", "stampTax", "slippage")}
        cost = money(sum(fees.values()))
        gross = money(sum(row["gain"] for row in changes)) if all(row["gain"] is not None for row in changes) else None
        net = money(gross - cost) if gross is not None else None
        # Mean-variance utility in yuan, risk aversion 3, over the remaining signal horizon.
        penalty = money(0.5 * risk_aversion * equity * (vol**2 - base_vol**2) * horizon / 252) if vol is not None and base_vol is not None else None
        if key == "HOLD":
            penalty = 0.
        utility = money(net - penalty) if net is not None and penalty is not None else None
        buys = any(row["delta"] > 0 for row in changes)
        reason = None
        if key != "HOLD":
            if any(o["shares"] == targets for o in result):
                reason = "交易单位或约束使方案与前项相同"
            elif penalty is None:
                reason = "缺少组合风险估计，无法比较增量风险"
            elif buys and recipe.targetVol and (vol is None or vol > recipe.targetVol + 1e-8):
                reason = "波动率超标或风险样本不足"
            elif require_positive_edge and buys and (net is None or net <= 0):
                reason = "缺少同期限收益证据或预期增益无法覆盖成本"
        result.append(dict(key=key, shares=targets, weights=weights, changes=changes, limits=limits,
                           cash=money(cash), gross=gross, cost=cost, net=net, annualVol=vol, riskPenalty=penalty,
                           utility=utility, blocked=reason, **fees))
    return result


def rule_choice(options):
    eligible = [o for o in options if o["blocked"] is None and o["utility"] is not None]
    return max(eligible, key=lambda o: o["utility"])
