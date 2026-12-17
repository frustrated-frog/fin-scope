"""Reconcile close-to-close changes from independent, settled books by holding stage."""

from collections import defaultdict
from datetime import date
from itertools import pairwise
from math import isfinite
from statistics import fmean

from ..forecast.trading_calendar import consecutive_observed_sessions
from .engine import money

STAGES = {"entry": "建仓日", "holding": "持有期", "exit": "清仓日", "cost": "税费"}
FIELDS = (*STAGES, "net")
GUIDE = """
pnlAttribution 用人民币元核对独立账本。difference 为策略减对照，entry 为建仓日，exit 为清仓日，
holding 为其余持有日（含加减仓、股息和未平仓损益），三项含滑点未扣税费，cost 为负税费。
四项相加等于 net。slippage 已含在成交价，openNet 已含在净额，不能重复加减。
stocks 为差额绝对值较大的证券，other 为其余合计。entryNext 为建仓开盘至次日开盘、exitThree 为清仓开盘至
第三个后续收盘的复权观察，均为样本内等权均值和有效笔数，不能当作可得收益或交易信号。
focus 给出相对拖累最大的阶段及其中负贡献最大的证券，仅用于排查，未必是整体亏损的原因。
先区分两组共同亏损与相对落后，再结合具体证券、金额和样本数，提出一条可证伪的改进及反例。
下一轮设计只用开发段和共同结算后的模拟证据。建仓日检查入场条件，持有期检查仓位、轮换或持仓衰减，
清仓日核对风险退出和隔夜变化，税费核对实际调仓量。只研究有证据的一项，不取消风险退出。
若有 reason，不得臆测拆分。禁止按证券、日期特判，不能用事后涨跌调参。
"""


def cents(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("金额或估值缺失")
    return round(money(value) * 100)


def observation(trades, indexes, field, anchor, horizon):
    values = [
        t[field][1]
        for t in trades
        if t.get(anchor)
        and indexes[t[anchor]] + horizon < len(indexes)
        and len(t.get(field, [])) > 1
        and t[field][1] is not None
        and isfinite(t[field][1])
    ]
    return {"count": len(values), "mean": round(fmean(values), 8) if values else None}


def amounts(parts):
    return {key: parts.get(key, 0) / 100 for key in FIELDS}


def breakdown(capital, days, metrics, review, orders, series):
    if review.get("reason"):
        raise ValueError(review["reason"])
    if "trades" not in review:
        raise ValueError("原档案缺少完整的逐笔持仓路径")
    if metrics.get("staleMarks") or metrics.get("unresolvedActionDays") or cents(review["unallocated"]):
        raise ValueError("存在旧价、未核权益或未分摊损益")
    fills = defaultdict(list)
    for order in orders:
        if order["action"] == "成交":
            fills[order["code"], order["at"][:10]].append(order)
    if sum(map(len, fills.values())) != metrics["fills"]:
        raise ValueError("成交记录与账户笔数不一致")
    stocks = defaultdict(lambda: defaultdict(int))
    daily = defaultdict(int)
    seen = set()
    indexes = {day: i for i, day in enumerate(days)}
    trades = review["trades"]
    for trade in trades:
        code, path = trade["code"], trade["path"]
        if (
            not path
            or path[0][0] != trade["start"]
            or trade.get("end") != (path[-1][0] if path[-1][2] == 0 else None)
            or path[0][2] <= 0
            or path[-1][2] < 0
            or (not trade.get("end") and path[-1][0] != days[-1])
            or any(point[2] <= 0 for point in path[:-1])
        ):
            raise ValueError("持仓起止与清仓记录不一致")
        stock = stocks[code]
        prior = fees = count = 0
        for i, (day, cumulative, _) in enumerate(path):
            if (code, day) in seen or indexes[day] != indexes[trade["start"]] + i:
                raise ValueError("持仓日期重复或不连续")
            seen.add((code, day))
            events = fills.pop((code, day), [])
            if (
                not i
                and not any(e["side"] == "BUY" for e in events)
                or day == trade.get("end")
                and not any(e["side"] == "SELL" for e in events)
            ):
                raise ValueError("建仓或清仓缺少实际成交")
            count += len(events)
            cost = sum(cents(e["fee"]) for e in events)
            fees += cost
            current = cents(cumulative)
            delta = current - prior
            key = "entry" if not i else "exit" if day == trade.get("end") else "holding"
            stock[key] += delta + cost
            stock["cost"] -= cost
            stock["net"] += delta
            daily[day] += delta
            prior = current
        if (prior, fees, count) != (cents(trade["net"]), cents(trade["fees"]), trade["fills"]):
            raise ValueError("持仓路径与成交净额或费用不一致")
    if fills:
        raise ValueError("存在未归入持仓路径的成交")
    total = {key: sum(row[key] for row in stocks.values()) for key in FIELDS}
    if -total["cost"] != cents(metrics["fees"]) or total["net"] != cents(metrics["net"] * capital):
        raise ValueError("阶段合计与账户税费或净损益不一致")
    opened = [t for t in trades if not t.get("end")]
    if (
        len(opened) != review["openPositions"]
        or len(trades) - len(opened) != review["closed"]
        or sum(cents(t["net"]) for t in opened) != cents(review["openNet"])
        or cents(review["closedNet"]) + cents(review["openNet"]) != total["net"]
    ):
        raise ValueError("清仓与在仓损益没有核平")
    cumulative = 0
    for day, nav in zip(days, series, strict=True):
        cumulative += daily[day]
        if cumulative != cents((nav - 1) * capital):
            raise ValueError(f"{day} 持仓损益与收盘净值不一致")
    result = amounts(total)
    result.update(
        closed=review["closed"],
        openPositions=review["openPositions"],
        openNet=review["openNet"],
        entryNext=observation(trades, indexes, "entryChange", "start", 1),
        exitThree=observation(trades, indexes, "afterExit", "end", 3),
    )
    for field in ("commission", "tax", "slippage"):
        result[field] = (
            sum(cents(t[field]) for t in trades) / 100 if all(t.get(field) is not None for t in trades) else None
        )
    if (
        result["commission"] is not None
        and result["tax"] is not None
        and cents(result["commission"]) + cents(result["tax"]) != -total["cost"]
    ):
        raise ValueError("佣金与印花税合计不符")
    return result, stocks


def compare(capital, days, main, peer):
    """Use only common contiguous settlement windows. Never estimate missing legs."""
    try:
        if (
            not days
            or not capital
            or capital <= 0
            or not all(consecutive_observed_sessions(a, b) for a, b in pairwise(map(date.fromisoformat, days)))
        ):
            return {"reason": "缺少共同连续收盘日期或本金"}
        left, a = breakdown(capital, days, *main)
        right, b = breakdown(capital, days, *peer)
    except ValueError as exc:
        return {"reason": str(exc)}
    except (KeyError, TypeError, IndexError):
        return {"reason": "缺少完整的逐日持仓或成交明细"}
    rows = []
    for code in a.keys() | b.keys():
        x, y = a.get(code, {}), b.get(code, {})
        parts = amounts({key: x.get(key, 0) - y.get(key, 0) for key in FIELDS})
        rows.append({"code": code, "strategy": x.get("net", 0) / 100, "control": y.get("net", 0) / 100, **parts})
    rows.sort(key=lambda r: (-abs(r["net"]), -abs(r["strategy"]), r["code"]))
    difference = {key: money(left[key] - right[key]) for key in FIELDS}
    worst = min(STAGES, key=difference.get)
    focus = None
    if difference[worst] < 0:
        drivers = sorted((r for r in rows if r[worst] < 0), key=lambda r: (r[worst], r["code"]))
        focus = {
            "stage": STAGES[worst],
            "amount": difference[worst],
            "drivers": [{"code": r["code"], "amount": r[worst]} for r in drivers[:3]],
        }
    other = {key: money(sum(r[key] for r in rows[5:])) for key in FIELDS}
    return {
        "start": days[0],
        "end": days[-1],
        "days": len(days),
        "capital": capital,
        "strategy": left,
        "control": right,
        "difference": difference,
        "focus": focus,
        "stocks": rows[:5],
        "remaining": len(rows[5:]),
        "other": other,
    }


def historical(sample):
    if "pnlAttribution" in sample:
        return sample["pnlAttribution"]
    if sample.get("unresolved") or sample.get("actionErrors") or sample.get("openingGaps"):
        return {"reason": "存在尚未核对的行情或权益"}
    try:
        days = [row[0] for row in sample["curve"]]
        legs = [
            (sample[arm], sample.get(review, {}), sample[orders], [row[i] for row in sample["curve"]])
            for i, (arm, review, orders) in enumerate(
                (("strategy", "tradeReview", "orders"), ("control", "controlReview", "controlOrders")), 1
            )
        ]
        if (days[0], days[-1], len(days)) != (sample["start"], sample["end"], sample["days"]):
            return {"reason": "归档日期与净值序列不一致"}
        return compare(sample["capital"], days, *legs)
    except (KeyError, IndexError, TypeError):
        return {"reason": "原档案缺少持仓或估值明细"}
