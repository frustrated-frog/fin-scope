"""Classify the six rights issues after execution, and trace stale endpoint marks.

All trades, carrying values and entitlements stay frozen. Later quotes are diagnostic only.
Issuer notices and the differing reference ratios are documented in the research review.
"""
from collections import Counter

from . import analysis, participation_notices, verify

# (code, ex day) -> (record day, cents per subscription, numerator per ten million).
# Recompute archived references using the reported actual ratio in Shenzhen and the
# announced offer in Shanghai. The latter is a reconciliation, not a new allotment.
SCALE = 10_000_000
RIGHTS = {
    ("000750", "2020-01-14"): ("2020-01-03", 325, 2915363),
    ("600008", "2020-09-29"): ("2020-09-18", 229, 3000000),
    ("000728", "2020-10-22"): ("2020-10-13", 544, 2966413),
    ("002142", "2021-12-02"): ("2021-11-23", 1997, 991299),
    ("601108", "2022-04-12"): ("2022-03-30", 680, 3000000),
    ("600958", "2022-04-29"): ("2022-04-20", 846, 2800000),
}


def rights(orders):
    result = {}
    for event in orders:
        if event["kind"] not in analysis.ISSUES or event["kind"] == "BASIS_GAP":
            continue
        key = code, day = event["code"], event["day"]
        if (key not in RIGHTS or event["kind"] != "UNEXPLAINED" or event["credited"] or event["bonus"]
                or code in result):
            raise ValueError(f"{day} {code} 权益未核对或重复入账")
        record, price, ratio = RIGHTS[key]
        numerator = verify.cents(event["prior"]) * SCALE + price * ratio
        divisor = SCALE + ratio
        if (numerator + divisor // 2) // divisor != verify.cents(event["reference"]):
            raise ValueError(f"{day} {code} 配股除权价与原始参考不符")
        result[code] = participation_notices.held(orders, code, record, day)
    return result


def holdings(orders, day):
    positions = Counter()
    for event in orders:
        if event["day"] <= day:
            if event["kind"] == "EXCHANGE":
                if positions[event["code"]] != event["surrendered"]:
                    raise ValueError("换股前持仓与交出数量不符")
                positions[event["code"]] = 0
                positions[event["target"]] += event["issued"]
                continue
            qty = event.get("filled", 0)
            positions[event["code"]] += (qty if event["kind"] == "BUY" else -qty) + event.get("bonus", 0)
    if any(n < 0 for n in positions.values()):
        raise ValueError("历史账户出现负股数")
    return +positions


def marks(book, row, tape, columns):
    """Check every held share, including an absent quote and a carried close on zero volume."""
    day = row["day"]
    end = tape.days.index(day)
    positions = holdings(book["orders"], day)
    value, result = 0., []
    for code, size in positions.items():
        quotes = tape.bars[:, columns[code]]
        quote = quotes[end]
        mark = float(quote["close"])
        if not (mark > 0 and quote["volume"] > 0):
            last = next(j for j in range(end-1, -1, -1) if quotes[j]["volume"] > 0 and quotes[j]["close"] > 0)
            previous = float(quotes[last]["close"])
            if not mark:
                mark = previous
            resume = next((j for j in range(end+1, len(quotes))
                           if quotes[j]["volume"] > 0 and quotes[j]["close"] > 0), None)
            result.append(dict(day=day, code=code, shares=size, mark=mark, last=tape.days[last],
                               lastClose=previous, quoted=bool(quote["close"] > 0),
                               nextDay=tape.days[resume] if resume is not None else None,
                               nextClose=float(quotes[resume]["close"]) if resume is not None else None))
        value += mark * size
    if (len(positions) != row["holdings"] or len(result) != row["stale"]
            or abs(value + row["cash"] + row["receivable"] - row["equity"]) > .011):
        raise ValueError(f"{day} 停牌持仓、数量或期末估值不平")
    return result


def review(book, metric, tape, columns, *, boundaries=()):
    curve, orders = book["curve"], book["orders"]
    pending = rights(orders)
    end = curve[-1].get("stale", 0)
    unresolved = sum(r.get("unresolved", 0) for r in curve)
    gaps = sum(r.get("basisGaps", 0) for r in curve)
    if (unresolved != len(pending) or metric["pending"] != len(pending) + end
            or any(r.get("longGaps") or r.get("writeDowns") for r in curve)
            or gaps != metric["basisGaps"] or gaps != sum(e["kind"] == "BASIS_GAP" for e in orders)):
        raise ValueError("盈利账户存有未归类的权益、减记或估值问题")
    stale = [mark for i in {*boundaries, len(curve)} if i and curve[i-1].get("stale")
             for mark in marks(book, curve[i-1], tape, columns)]
    return dict(rights=pending, marks=sorted(stale, key=lambda v: (v["day"], v["code"])))
