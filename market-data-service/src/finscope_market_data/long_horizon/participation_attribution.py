"""Link active P&L in cents to an arbitrary month or year without resetting holdings."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import fsum, isclose, isfinite

from . import statistics
from .verify import cents

EFFECTS = ("tracking", "style", "holdings", "cash", "receivable", "fees", "slippage")


def flows(events):
    """Daily per-code proceeds plus entitlements. Slippage uses booked gross versus raw open."""
    proceeds, costs = Counter(), Counter()
    fees = slip = fills = credited = 0
    for event in events:
        code, kind = event["code"], event["kind"]
        if kind not in ("BUY", "SELL"):
            credit = cents(event.get("credited", 0))
            proceeds[code] += credit
            credited += credit
            continue
        gross, fee, qty = cents(event["gross"]), cents(event["fee"]), event["filled"]
        sign = 1 if kind == "BUY" else -1
        diff = sign * (gross - qty * cents(event["opening"]))
        if min(gross, fee, qty, diff) < 0 or not qty and (gross or fee):
            raise ValueError("归因发现负成本或空单收费")
        proceeds[code] -= sign * gross + fee
        costs[code] += fee + diff
        fees += fee
        slip += diff
        fills += int(qty > 0)
    return proceeds, costs, fees, slip, fills, credited


def account(book, dates, fund):
    """Rebuild yesterday's marked inventory per security from signed fills and net P&L."""
    events = defaultdict(list)
    for event in book["orders"]:
        events[event["day"]].append(event)
    initial = cents(book["capital"])
    cash, receivable, inventory = initial, 0, {}
    equity, effects, securities = [initial], [], []
    for i, (day, row, changes) in enumerate(zip(dates[1:], book["curve"], book["contributions"], strict=True), 1):
        flows_in, costs, fees, slip, fills, credits = flows(events.pop(day, ()))
        if (day != row["day"] or fills != row.get("fills", 0) or fees != cents(row.get("fees", 0))
                or abs(slip - row.get("slippage", 0) * 100) > .501 * fills + 1e-6):
            raise ValueError(f"{day} 逐笔费用、滑点或日期不符")
        rf = statistics.change(fund, i-1, i)
        held, pnl, current = {}, 0, {}
        for code in sorted(inventory.keys() | changes.keys() | flows_in.keys()):
            value = cents(changes.get(code, 0.))
            before = inventory.get(code, 0)
            after = before + value - flows_in[code]
            if after < 0:
                raise ValueError(f"{day} {code} 归因还原的持仓为负")
            if after:
                current[code] = after
            held[code] = value + costs[code] - before * rf
            pnl += value
        effects.append(dict(holdings=fsum(held.values()), cash=-cash * rf, receivable=-receivable * rf,
                            fees=-fees, slippage=-slip))
        securities.append(held)
        inventory = current
        cash += sum(flows_in.values()) - credits
        receivable += credits
        equity.append(equity[-1] + pnl)
        if (cash != cents(row["cash"]) or receivable != cents(row["receivable"]) or min(cash, receivable) < 0
                or equity[-1] != cents(row["equity"]) or equity[-1] != cash + receivable + sum(inventory.values())
                or not isclose(fsum(effects[-1].values()), pnl - equity[-2] * rf, rel_tol=0, abs_tol=1e-5)):
            raise ValueError(f"{day} 归因无法逐分还原现金、应收、权益或日收益差")
    if events:
        raise ValueError("归因账本存在区间外事件")
    return equity, effects, securities


@dataclass(frozen=True)
class Attribution:
    dates: list
    index: list
    passive: list
    fund: list
    equity: list
    effects: list
    securities: list

    @classmethod
    def build(cls, book, dates, index, passive, fund):
        if (len(dates) < 2 or dates != sorted(set(dates)) or cents(book["capital"]) <= 0
                or any(len(v) != len(dates) or not all(isfinite(x) and x > 0 for x in v)
                       for v in (fund, passive, index))):
            raise ValueError("归因所需的基准日期、净值或本金不完整")
        return cls(dates, index, passive, fund, *account(book, dates, fund))

    def window(self, a, b, *, details=False):
        if not 0 <= a < b < len(self.dates):
            raise ValueError("归因窗口必须含前收和至少一个交易日")
        net, index, broad, fund = (statistics.change(path, a, b)
                                   for path in (self.equity, self.index, self.passive, self.fund))
        # Expanding product(A) - product(F) uses portfolio returns before day t and fund returns after t.
        weights = [self.fund[b] / self.fund[i+1] / self.equity[a] for i in range(a, b)]
        result = dict(tracking=broad-index, style=fund-broad)
        for k in EFFECTS[2:]:
            result[k] = fsum(w * effect[k] for w, effect in zip(weights, self.effects[a:b], strict=True))
        if not isclose(fsum(result.values()), net - index, rel_tol=0, abs_tol=1e-10):
            raise ValueError("归因分项未还原沪深 300 收益差")
        output = dict(start=self.dates[a+1], end=self.dates[b], net=net, index=index, effects=result)
        if details:
            codes = Counter()
            for weight, day in zip(weights, self.securities[a:b], strict=True):
                codes.update({k: weight * v for k, v in day.items()})
            if not isclose(fsum(codes.values()), result["holdings"], rel_tol=0, abs_tol=1e-10):
                raise ValueError("逐股贡献未还原持股相对收益")
            ordered = sorted(codes.items(), key=lambda kv: (kv[1], kv[0]))
            output["positive"] = [dict(code=k, value=v) for k, v in reversed(ordered) if v > 0][:5]
            output["negative"] = [dict(code=k, value=v) for k, v in ordered if v < 0][:5]
        return output
