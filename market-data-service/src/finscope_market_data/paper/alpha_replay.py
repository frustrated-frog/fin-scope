"""Historical daily decisions valued at raw prices, using the forward opening matcher."""
from .releases.orders_v1 import plan_orders

from collections import Counter, defaultdict
from .alpha_open import match
from .alpha_trials import lot
from .engine import new_book





def historical(panel, tape, days, ranks, key, capital, duration, stop, weak=None, halt_at=None):
    book = new_book(capital)
    equity = peak = capital
    dd = 0.0
    base = panel.index[panel.days[panel.days.index(days[0]) - 1]]["close"]
    curve, events = [], []
    issues = Counter()
    changes = set()
    pnl = defaultdict(float)
    for age, day in enumerate(days):
        prev = panel.days[panel.days.index(day) - 1]
        held = book["positions"]
        orders = plan_orders(book, ranks[day], key, age, equity, duration, stop, weak,
                             halt_at is not None and dd >= halt_at, tape, prev, day, panel.names, issues)
        bars = {o["code"]: tape.first(o["code"], day) for o in orders}
        old = {c: sum(q for _, q in p["lots"]) * p["mark"] for c, p in held.items()}
        # Check both carried and exiting holdings for an adjustment in the overnight interval.
        for c in held:
            a, b = panel.prices[prev].get(c), panel.prices[day].get(c)
            x, y = tape.close(c, prev), tape.close(c, day)
            if a and b and x and y and abs(b.close / a.close / (y / x) - 1) > 0.003:
                changes.add((day, c))
        block = match(dict(day=day, accounts={"study": dict(orders=orders, age=age, book=book)}), bars)[
            "study"
        ]
        book = block["book"]
        for e in block["orders"]:
            events.append(e)
            if e["action"] != "成交":
                if bars[e["code"]] is None:
                    issues["缺首根五分钟线"] += 1
                continue
            gross = e["price"] * e["quantity"]
            pnl[e["code"]] += (-gross if e["side"] == "BUY" else gross) - e["fee"]
        equity = book["cash"]
        for c, value in old.items():
            pnl[c] -= value
        for c, p in book["positions"].items():
            last = tape.close(c, day)
            if last:
                p["mark"] = last
            else:
                issues["缺收盘估值"] += 1
            value = sum(q for _, q in p["lots"]) * p["mark"]
            pnl[c] += value
            equity += value
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
        curve.append(
            dict(
                day=day,
                net=equity / capital - 1,
                index=panel.index[day]["close"] / base - 1,
                weight=1 - book["cash"] / equity,
            )
        )
    if changes:
        issues["持仓跨疑似除权息日，未计公司行动"] = len(changes)
    return dict(
        key=key,
        capital=capital,
        net=curve[-1]["net"],
        excess=curve[-1]["net"] - curve[-1]["index"],
        dd=dd,
        fees=book["fees"],
        fills=book["fills"],
        curve=curve,
        orders=events,
        open=len(book["positions"]),
        stale=issues["缺收盘估值"],
        issues=dict(issues),
        contributions=sorted(
            [dict(code=c, name=panel.names.get(c, c), pnl=round(v, 2)) for c, v in pnl.items()],
            key=lambda r: -abs(r["pnl"]),
        ),
    )


def sources_of_return(result, raw):
    """Attribute archived fills between closes, including sell-day overnight returns."""
    capital=result["capital"]
    holdings={}
    before=capital
    daily=[]
    for mark in result["curve"]:
        day=mark["day"];fees=overnight=intraday=0.;complete=True
        changed={k:[v[0],v[1]] for k,v in holdings.items()}
        orders=[o for o in result["orders"] if o["available"][:10]==day and o["action"]=="成交"]
        for code,(quantity,prior) in holdings.items():
            bar=raw.first(code,day)
            if not bar:
                complete=False
                continue
            overnight+=quantity*(bar.open-prior)
            changed[code]=[quantity,bar.open]
        for o in orders:
            c=o["code"];q=o["quantity"];price=o["price"];fees+=o["fee"]
            n,basis=changed.get(c,[0,0])
            if o["side"]=="BUY":
                changed[c]=[n+q,(n*basis+q*price)/(n+q)]
            else:
                intraday+=q*(price-basis);changed[c]=[n-q,basis]
        holdings={}
        for c,(q,basis) in changed.items():
            if q:
                close=raw.close(c,day)
                if close is None:
                    complete=False
                    close=basis
                intraday+=q*(close-basis);holdings[c]=(q,close)
        after=capital*(1+mark["net"])
        daily.append(dict(day=day,overnight=overnight/capital,intraday=intraday/capital,cost=fees/capital,
                          actual=(after-before)/capital,complete=complete));before=after
    residual=result["net"]-sum(r["overnight"]+r["intraday"]-r["cost"] for r in daily)
    return dict(net=result["net"],overnight=sum(r["overnight"] for r in daily),intraday=sum(r["intraday"] for r in daily),
                cost=result["fees"]/capital,residual=residual,reconciled=all(r["complete"] for r in daily) and abs(residual)<.00005,
                days=len(daily),fills=result["fills"],daily=daily)
