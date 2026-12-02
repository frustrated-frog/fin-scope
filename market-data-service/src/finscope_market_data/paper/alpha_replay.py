"""Historical daily decisions valued at raw prices, using the forward opening matcher."""

from collections import Counter, defaultdict
from .alpha_open import match
from .alpha_trials import lot
from .engine import new_book


def plan_orders(book, ranked, key, age, equity, duration, stop, weak, halted, tape, prev, day, names, issues):
    orders, occupied = [], set()
    held = book["positions"]
    for c, p in held.items():
        reason = (
            "账户回撤触及上限"
            if halted
            else "持有期满"
            if age - p["start"] >= duration
            else "收盘止损"
            if p["mark"] <= p["entry"] * (1 - stop)
            else "行业或事件条件失效"
            if weak and weak(day, c, p)
            else None
        )
        if reason and key != "hold":
            orders.append(dict(code=c, sector=p["sector"], side="SELL", note=reason))
        else:
            occupied.add(p["sector"])
    if not (key == "hold" and book["fills"]) and not halted:
        for c, sector, note in ranked:
            if len(occupied) >= 3:
                break
            if c in held or sector in occupied:
                continue
            price = tape.close(c, prev)
            if not price:
                issues["缺盘前未复权价"] += 1
                continue
            if price * lot(c) + 5 > equity / 3:
                continue
            orders.append(dict(code=c, sector=sector, note=note, side="BUY", budget=equity / 3))
            occupied.add(sector)
    for o in orders:
        o.update(available=day + "T09:30", name=names.get(o["code"], o["code"]))
    return orders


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
