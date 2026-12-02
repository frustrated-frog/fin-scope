"""Cash, cost basis and units for strategies sharing one execution account."""
from .engine import money


def split_amount(amount, weights):
    # Allocate whole cents with a stable largest-remainder tie break.
    from .managed_engine import distribute
    sign = -1 if amount < 0 else 1
    return {k: sign * n / 100 for k, n in distribute(round(abs(money(amount)) * 100), weights).items()}


def open_ledger(state, budgets):
    if "sleeves" in state:
        return
    book = state["book"]
    cash = split_amount(book["cash"], budgets)
    claims = split_amount(book.get("dividendReceivable", 0), budgets)
    state["sleeves"] = {
        k: dict(cash=cash.get(k, 0.), basis={}, realized=0., fees=0., receivable=claims.get(k, 0.),
                flow=0., units=0., lastNav=1., execution=0.) for k in budgets}
    state["capitalWeights"] = dict(budgets)
    state["ledgerStart"] = state["last"]
    for c, position in book["positions"].items():
        for k, basis in split_amount(position["cost"], state["owners"].get(c, {})).items():
            state["sleeves"][k]["basis"][c] = basis
    for k, r in state["sleeves"].items():
        value = valuation(state, k)["equity"]
        r.update(units=value, grossUnits=value, flow=value, opening=value)


def valuation(state, key):
    r = state["sleeves"][key]
    market = money(sum(v.get(key, 0) * state["marks"].get(c, 0) for c, v in state["owners"].items()))
    value = money(r["cash"] + r["receivable"] + market)
    nav = value / r["units"] if r["units"] > 1e-9 else r["lastNav"]
    gross_units = r.get("grossUnits", r["units"])
    gross_nav = (value + r["fees"] - r["execution"]) / gross_units if gross_units > 1e-9 else r.get("lastGrossNav",1.)
    return dict(equity=value, grossNav=gross_nav, invested=market, cash=r["cash"], receivable=r["receivable"], nav=nav,
                units=r["units"], netFlows=r["flow"], profit=money(value-r["flow"]), fees=r["fees"],
                realized=r["realized"], unrealized=money(market-sum(r["basis"].values())), execution=r["execution"])


def member_positions(state, key):
    """Attribute the master account's dated sellable/frozen lots across their current owners."""
    from .managed_engine import distribute
    result = {}
    for code, position in state["book"]["positions"].items():
        remaining = dict(state["owners"].get(code, {}))
        if not remaining.get(key):
            continue
        lots = []
        for day, shares in position["lots"]:
            portions = distribute(shares, remaining)
            if portions.get(key):
                lots.append([day, portions[key]])
            for owner, count in portions.items():
                remaining[owner] -= count
        result[code] = dict(lots=lots, cost=state["sleeves"][key]["basis"].get(code, 0.),
                            price=state["marks"][code])
    return result


def trade(state, key, code, old_quantity, delta, gross, fee):
    if not delta:
        return
    r = state["sleeves"][key]
    basis = r["basis"].get(code, 0.)
    if delta > 0:
        r["basis"][code] = money(basis + gross + fee)
        r["cash"] = money(r["cash"] - gross - fee)
    else:
        sold = money(basis * -delta / old_quantity)
        r["basis"][code] = money(basis - sold)
        r["realized"] = money(r["realized"] + gross - fee - sold)
        r["cash"] = money(r["cash"] + gross - fee)
    r["fees"] = money(r["fees"] + fee)


def cross(state, code, before, price, at):
    after = state["owners"][code]
    delta = {k: after.get(k, 0) - before.get(k, 0) for k in before.keys() | after.keys()}
    total = money(price * sum(q for q in delta.values() if q > 0))
    for direction in (-1, 1):
        amounts = split_amount(total, {k: q * direction for k, q in delta.items()})
        for k, gross in amounts.items():
            trade(state, k, code, before.get(k, 0), delta[k], gross, 0.)
            state.setdefault("capitalEvents", []).append(dict(at=at, kind="CROSS", strategy=k, code=code,
                quantity=delta[k], amount=gross, price=price))


def transfer(state, donor, recipient, amount, at):
    amount = money(min(amount, state["sleeves"][donor]["cash"], valuation(state, donor)["equity"]))
    if amount <= 0:
        return 0.
    for k, flow in ((donor, -amount), (recipient, amount)):
        row = state["sleeves"][k]
        values = valuation(state, k)
        nav, gross_nav = values["nav"], values["grossNav"]
        if min(nav,gross_nav) <= 0:
            raise ValueError("策略净值非正，不能按份额进行资金调拨")
        row.update(grossUnits=max(0., row.get("grossUnits",row["units"])+flow/gross_nav), lastGrossNav=gross_nav,
                   units=max(0., row["units"] + flow/nav), lastNav=nav,
                   cash=money(row["cash"] + flow), flow=money(row["flow"] + flow))
    state.setdefault("capitalEvents", []).append(dict(at=at, kind="TRANSFER", source=donor, target=recipient, amount=amount))
    return amount


def limits(state, nav):
    capacities = state.get("capitalDecision", {}).get("capacities", {})
    return {k: min(nav*w, capacities.get(k, nav))
            for k, w in state["capitalWeights"].items() if k != "reserve"}


def approve_purchase(state, marks, nav, price, fee, portions, *, internal=False):
    gross = split_amount(sum(portions.values()) * price, portions)
    charges = split_amount(fee, portions)
    bounds = limits(state, nav - fee)
    reserve = state["capitalWeights"].get("reserve", 0.) * (nav-fee)
    if not internal and state["book"]["cash"] - sum(gross.values()) - fee < reserve - .005:
        return "总账户预留现金不足"
    for k, amount in gross.items():
        used = sum(groups.get(k, 0)*marks.get(c, 0) for c, groups in state["owners"].items())
        if used + amount > bounds[k] + .005:
            return f"策略 #{k} 超出资金预算或容量上限"
        if amount + charges.get(k, 0.) > state["sleeves"][k]["cash"] + .005:
            return f"策略 #{k} 可用现金不足"
    return None


def settle_budgets(state, at):
    values = {k: valuation(state, k)["equity"] for k in state["sleeves"]}
    total = sum(values.values())
    gaps = {k: money(total * state["capitalWeights"][k] - v) for k, v in values.items()}
    for recipient in sorted(gaps):
        for donor in sorted(gaps):
            if gaps[recipient] > .005 and gaps[donor] < -.005:
                paid = transfer(state, donor, recipient, min(gaps[recipient], -gaps[donor]), at)
                gaps[recipient] -= paid
                gaps[donor] += paid
    state["pendingCapital"] = any(v > .01 for v in gaps.values()) and any(v < -.01 for v in gaps.values())


def close_summary(state):
    if "sleeves" not in state:
        return None
    rows = {k: valuation(state, k) for k in state["sleeves"]}
    return dict(start=state["ledgerStart"], weights=state["capitalWeights"], rows=rows,
                events=list(state.get("capitalEvents", [])), decision=state.get("capitalDecision"))
