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
        r.update(units=value, flow=value, opening=value)


def valuation(state, key):
    r = state["sleeves"][key]
    market = money(sum(v.get(key, 0) * state["marks"].get(c, 0) for c, v in state["owners"].items()))
    value = money(r["cash"] + r["receivable"] + market)
    nav = value / r["units"] if r["units"] > 1e-9 else r["lastNav"]
    return dict(equity=value, invested=market, cash=r["cash"], receivable=r["receivable"], nav=nav,
                units=r["units"], netFlows=r["flow"], profit=money(value-r["flow"]), fees=r["fees"],
                realized=r["realized"], unrealized=money(market-sum(r["basis"].values())), execution=r["execution"])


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
        nav = valuation(state, k)["nav"]
        if nav <= 0:
            raise ValueError("策略净值非正，不能按份额进行资金调拨")
        row.update(units=max(0., row["units"] + flow/nav), lastNav=nav,
                   cash=money(row["cash"] + flow), flow=money(row["flow"] + flow))
    state.setdefault("capitalEvents", []).append(dict(at=at, kind="TRANSFER", source=donor, target=recipient, amount=amount))
    return amount


def fund_purchases(state, at):
    for key, row in state["sleeves"].items():
        if row["cash"] < -.005:
            for donor in sorted(state["sleeves"]):
                if donor != key and row["cash"] < -.005:
                    transfer(state, donor, key, -row["cash"], at)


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


def close_summary(state):
    if "sleeves" not in state:
        return None
    rows = {k: valuation(state, k) for k in state["sleeves"]}
    return dict(start=state["ledgerStart"], weights=state["capitalWeights"], rows=rows,
                events=list(state.get("capitalEvents", [])), decision=state.get("capitalDecision"))
