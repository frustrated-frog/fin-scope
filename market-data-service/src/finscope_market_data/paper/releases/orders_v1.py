"""Version 1 executable policy."""
from ..alpha_trials import lot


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
