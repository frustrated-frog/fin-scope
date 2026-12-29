"""Independent read-only checks on sealed accounts. No signal model or order simulator is called."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from math import floor, isclose, isfinite
from pathlib import Path

from . import market, results
from .protocol import CANDIDATES, CAPITAL, END, FIRST_SIGNAL, MATCHES
from .signals import LABELS

PREFIXES = (date(2022, 12, 30), date(2023, 12, 29), date(2024, 12, 31))
ONE = Decimal("1")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def cents(value):
    # Ordinary prices and booked amounts often land exactly on an integer cent.
    # Keep fractional cents, half-cent ties and large values on the decimal path.
    if isinstance(value, float):
        scaled = float(value) * 100
        if abs(scaled) < 1e12 and scaled.is_integer():
            return int(scaled)
    return int((Decimal(str(value)) * 100).quantize(ONE, rounding=ROUND_HALF_UP))


def transaction(event, prior, bar, volume, sellable, *, friction=1):
    day, code, size = event["day"], event["code"], event["filled"]
    label = f"{day} {code}"
    require(event["signal"] == prior and event["opening"] == bar["opening"], f"{label} 信号或开盘价错位")
    require(0 <= size <= min(volume // 100, event["planned"]), f"{label} 成交数量或容量")
    require(bool(event["reason"]) == (not size or size < event["planned"]), f"{label} 未成交原因")
    if not size:
        require(not any(event[k] for k in ("fee", "gross", "price")), f"{label} 空单收取费用")
        return 0
    sign = 1 if event["kind"] == "BUY" else -1
    lot = 200 if code.startswith(("688", "689")) else 100
    if sign < 0:
        require(size <= sellable, f"{label} 可卖数量违反 T+1")
    else:
        require(not bar["risk"] and not bar["exit"], f"{label} 风险证券买入")
    require(size % lot == 0 or (sign < 0 and size == sellable), f"{label} 非整手")
    expected = event["opening"] * (1 + sign * .0005 * friction)
    require(event["opening"] > 0 and abs(expected - event["price"]) <= .000050001, f"{label} 滑点")
    gross = cents(Decimal(str(event["price"])) * size)
    require(cents(event["gross"]) == gross, f"{label} 成交金额")
    # Multiply before rounding. The broker minimum also scales in the stress case.
    commission = max(500 * friction, (gross * 3 * friction + 5000) // 10000)
    transfer = (gross * (2 if day < "2022-04-29" else 1) + 50000) // 100000
    if day < "2015-08-01":
        transfer = (size * 3 + 50) // 100 if code.startswith("6") else (gross * 255 + 5_000_000) // 10_000_000
    stamp = (gross * (10 if day < "2023-08-28" else 5) + 5000) // 10000 if sign < 0 else 0
    fee = commission + transfer + stamp
    require(cents(event["fee"]) == fee, f"{label} 成交费用与费率不符")
    return -sign * gross - fee


def exchange(event, term, shares, marks, pnl, registered):
    """Independently reconstruct delivery with integer arithmetic and registered inventory."""
    source, target = event["code"], event["target"]
    size = shares[source]
    require(term and term.target == target and size == registered == event["surrendered"] and size > 0,
            "换股登记数量或代码不符")
    offset = term.denominator - 1 if term.extra else 0
    assigned = (size * term.numerator + offset) // term.denominator
    value = size * marks[source]
    require(assigned == event["issued"] and assigned > 0 and value == cents(event["carried"]) and value > 0,
            "换股股数或转入账面值不符")
    shares[source] = 0
    shares[target] += assigned
    pnl[source] += value
    pnl[target] -= value


def account(path, tape, first, *, friction=1, delay=1, on_mark=None, paydays=None):
    """Rebuild balances in integer cents using yesterday's inventory and the original quotes."""
    require(friction in (1, 2) and type(delay) is int and 1 <= delay <= 5, "未知交易压力情景")
    columns = {code: i for i, code in enumerate(tape.codes)}
    cash = equity = cents(path["capital"])
    receivable = 0
    payments, confirmed = Counter(), set()
    shares, marks = Counter(), Counter()
    orders, targets = defaultdict(list), {}
    for event in path["orders"]:
        orders[event["day"]].append(event)
    for selection in path["selections"]:
        require(selection["day"] not in targets and len(selection["targets"]) == len(set(selection["targets"])),
                "同一信号重复选股")
        targets[selection["day"]] = set(selection["targets"])
    checks = Counter()
    exchanges = getattr(tape, "exchanges", ())
    registered = {}
    for i, (row, reported) in enumerate(zip(path["curve"], path["contributions"], strict=True), first + 1):
        day, prior = tape.days[i], tape.days[i - 1]
        require(row["day"] == day, f"{day} 账本日期错位")
        old = shares.copy()
        due = {s.source: s for s in exchanges if s.listing == day and registered.get(s)}
        require(len(due) == row.get("exchanges", 0), f"{day} 换股次数不符")
        pnl = Counter({code: -qty * marks[code] for code, qty in old.items()})
        fees = fills = 0
        for event in orders.pop(day, ()):
            code, kind = event["code"], event["kind"]
            j = columns[code]
            if kind in ("BUY", "SELL"):
                signal = tape.days[i - delay] if i - delay >= first else None
                require(signal in targets and (kind == "SELL" or code in targets[signal]), f"{day} {code} 缺少选股信号")
                delta = transaction(event, signal, tape.bars[i, j], int(tape.bars[i - 1, j]["volume"]),
                                    old[code], friction=friction)
                if kind == "SELL":
                    old[code] -= event["filled"]
                    shares[code] -= event["filled"]
                else:
                    shares[code] += event["filled"]
                cash += delta
                require(cash >= 0, f"{day} 账户透支")
                pnl[code] += delta
                fees += cents(event["fee"])
                fills += int(event["filled"] > 0)
                checks["orders"] += 1
            elif kind == "EXCHANGE":
                term = due.pop(code, None)
                exchange(event, term, shares, marks, pnl, registered.get(term))
                checks["exchanges"] += 1
            elif kind == "WRITE_DOWN":
                require(cents(event["loss"]) == shares[code] * marks[code], f"{day} {code} 减记金额")
                marks[code] = 0
            else:
                credited, bonus = cents(event["credited"]), event["bonus"]
                if kind in ("BASIS_GAP", "MATCH", "HALT_CASH", "HALT_BONUS"):
                    terms = tape.actions[day, code]
                    require(all(t["verified"] and t["record"] == prior and t["ex"] == day for t in terms),
                            f"{day} {code} 分配日期")
                    entitlement = sum(Decimal(str(t["cash"])) * old[code] * 4 / 5 for t in terms)
                    stock = floor(old[code] * sum(t["shares"] for t in terms) + 1e-8)
                    require(cents(entitlement) == credited and stock == bonus, f"{day} {code} 分配金额")
                    if kind in ("HALT_CASH", "HALT_BONUS"):
                        quote = tape.bars[i, j]
                        require(not quote["close"] and not quote["opening"] and not quote["volume"]
                                and not quote["previous"] and not quote["exit"] and old[code] > 0
                                and all(t["notice"] <= prior for t in terms), f"{day} {code} 停牌分配条件不符")
                        net = Decimal(marks[code]) / 100
                        if kind == "HALT_CASH":
                            require(all(t["cash"] > 0 and not t["shares"] for t in terms),
                                    f"{day} {code} 停牌现金条件不符")
                            net -= sum(Decimal(str(t["cash"])) for t in terms)
                        else:
                            require(bonus > 0 and all(not t["cash"] and t["shares"] > 0 for t in terms),
                                    f"{day} {code} 停牌转增条件不符")
                            net = net * old[code] / (old[code] + bonus)
                        require(cents(event["prior"]) == marks[code] and 0 < cents(net) == cents(event["reference"]),
                                f"{day} {code} 停牌除息估值不符")
                        marks[code] = cents(net)
                else:
                    require(not credited and not bonus, f"{day} {code} 待核权益入账")
                shares[code] += bonus
                receivable += credited
                if credited and paydays and (pay := paydays.get((day, code))):
                    require(day <= pay and not bonus and (day, code) not in confirmed,
                            f"{day} {code} 现金派发日、重复记录或分配类型错误")
                    confirmed.add((day, code))
                    payments[pay] += credited
                    checks["payments"] += 1
                pnl[code] += credited
                checks["actions"] += 1
        require(not due, f"{day} 遗漏换股")
        if payments or "settled" in row:
            # The opening trades above must have enough cash before any payment due today.
            paid = payments.pop(day, 0)
            require(0 <= paid <= receivable and paid == cents(row.get("settled", 0)), f"{day} 股息派发不符")
            receivable -= paid
            cash += paid
            checks["settledCents"] += paid
        for term in exchanges:
            if term.record == day:
                registered[term] = shares[term.source]
            if term.record < day < term.listing:
                require(shares[term.source] == registered.get(term, 0), f"{day} 登记后换股数量变动")
        shares = +shares
        market_value = 0
        stale = {}
        for code, quantity in shares.items():
            bar = tape.bars[i, columns[code]]
            close = bar["close"]
            if close > 0:
                marks[code] = cents(close)
            value = marks[code] * quantity
            if on_mark and (not close or not bar["volume"]):
                stale[code] = value
            pnl[code] += value
            market_value += value
        require((row.get("fills", 0), cents(row.get("fees", 0)), row["holdings"]) == (fills, fees, len(shares)),
                f"{day} 成交或持仓汇总")
        require(all(pnl[k] == cents(reported.get(k, 0)) for k in pnl.keys() | reported.keys()), f"{day} 逐股归因")
        equity += sum(pnl.values())
        require(equity == cash + receivable + market_value and cents(row["equity"]) == equity
                and cents(row["cash"]) == cash and cents(row["receivable"]) == receivable, f"{day} 资产不平")
        if on_mark:
            on_mark(row, equity, stale)
        checks["fills"] += fills
        checks["accountDays"] += 1
    require(not payments, "存在未入账的已确认派息")
    require(not orders, "存在区间外委托")
    return checks


def prefix(old, report):
    """A longer archive cannot change a prior vintage. The final close has no next session yet."""
    prior = old["study"]
    n = len(prior["dates"])
    through = prior["dates"][-1]
    for name in ("dates", "index", "passive"):
        require(prior[name] == report["study"][name][:n], f"{through} 基准或交易日变化")
    for name in ("packages", "valuations"):
        current = report["evidence"]["sources"][name]
        for day, value in old["evidence"]["sources"][name].items():
            require(value == current.get(day), f"{day} 归档输入变化")
    before, after = (r["evidence"]["portfolios"] for r in (old, report))
    require(before.keys() == after.keys(), "策略集合变化")
    paths = 0
    for key, group in before.items():
        for path, full in zip(group, after[key], strict=True):
            for name in ("capital", "case", "peer"):
                require(path[name] == full[name], f"{key} 账户规格变化")
            for name in ("curve", "contributions", "orders", "selections"):
                if name in ("curve", "contributions"):
                    expected = full[name][:n - 1]
                else:
                    expected = [r for r in full[name] if r["day"] < through
                                or (name == "orders" and r["day"] == through)]
                require(path[name] == expected, f"{through} {key} {name} 历史发生变化")
            paths += 1
    return paths


def verify(root, through=END, *, prefixes=()):
    report = results.read(root, through, with_evidence=True)
    require(report, f"没有 {through} 封存档案")
    tape = market.load(root, through)
    summary = reconcile(report, tape)
    for day in prefixes:
        old = results.read(root, day, with_evidence=True)
        require(old and day < through, f"缺少早期封存 {day} 或日期不早于终点")
        summary["prefixPaths"] += prefix(old, report)
    return dict(summary)


def reconcile(report, tape):
    require(report["evidence"]["sources"] == tape.sources, "原始行情或估值、分配资料与封存不符")
    first = tape.days.index(FIRST_SIGNAL)
    study = report["study"]
    require(study["dates"] == list(tape.days[first:]) and study["index"] == tape.index[first:].tolist()
            and study["passive"] == tape.passive[first:].tolist(), "基准或交易日归档与行情不符")
    summary = Counter()
    keys = [s["key"] for s in study["strategies"]]
    require(len(keys) == len(LABELS) and set(keys) == set(LABELS) == set(report["evidence"]["portfolios"]),
            "封存候选或对照缺失、重复")
    for strategy in study["strategies"]:
        key = strategy["key"]
        paths = report["evidence"]["portfolios"][key]
        require(len(paths) == (5 + MATCHES if key in CANDIDATES else 1), f"{key} 账户数量")
        require(paths[0]["case"] == "base" and paths[0]["peer"] is None and paths[0]["capital"] == CAPITAL,
                f"{key} 主账户本金或场景不一致")
        require(len(set((path["case"], path["peer"]) for path in paths)) == len(paths), f"{key} 场景重复")
        for path in paths:
            require([r["day"] for r in path["curve"]] == study["dates"][1:], f"{key} 日历错位")
            require(all(isfinite(r["equity"]) and r["equity"] > 0 and 0 <= r["cash"] <= r["equity"]
                        and 0 <= r["exposure"] <= 1.000001 for r in path["curve"]), f"{key} 资产越界")
            summary["paths"] += 1
        nav = [CAPITAL] + [r["equity"] for r in paths[0]["curve"]]
        require(nav == strategy["equity"], f"{key} 报告净值与账本不符")
        for name, period in study["periods"].items():
            net = nav[period["until"]] / nav[period["offset"]] - 1
            require(isclose(net, strategy["windows"][name]["net"], abs_tol=1e-10), f"{key} {name} 区间收益不符")
        summary.update(account(paths[0], tape, first))
        summary["accounts"] += 1
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线反算主账本，可同时比对预先封存的历史截点")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--through", type=date.fromisoformat, default=END)
    parser.add_argument("--prefixes", action="store_true")
    args = parser.parse_args()
    earlier = [d for d in PREFIXES if d < args.through] if args.prefixes else []
    print(verify(args.root, args.through, prefixes=earlier))
