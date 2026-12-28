"""Calendar P&L for continuous, independently financed accounts. Amounts in integer cents."""
from collections import Counter
from math import isclose
import re

from . import earnings_limits as limits, participation_risk as risk, replay, verify

PAIRS = tuple((d, k) for b, d in limits.ARMS for k in dict.fromkeys((b, limits.B)))


def yearly(books, accounts, dates, case):
    balances = {}
    for rule in limits.RULES:
        book = books[rule][case]
        risk.account(book, dates, accounts[rule][case], case)
        equity = verify.cents(book["capital"])
        for point, changes in zip(book["curve"], book["contributions"], strict=True):
            year = point["day"][:4]
            ledger = balances.setdefault(year, {}).setdefault(rule, Counter())
            daily = {code: verify.cents(value) for code, value in changes.items()}
            ledger.update(daily)
            equity += sum(daily.values())
            if equity != verify.cents(point["equity"]):
                raise ValueError("日内逐股损益无法还原收盘权益")
    return balances


def difference(left, right):
    values = [(code, left[code], right[code]) for code in left.keys() | right.keys() if left[code] != right[code]]
    ordered = sorted(values, key=lambda row: (row[2] - row[1], row[0]))
    return dict(count=len(ordered), positive=sum(max(a-b, 0) for _, a, b in ordered),
                negative=sum(min(a-b, 0) for _, a, b in ordered),
                gains=[list(row) for row in ordered if row[1] > row[2]][:3],
                losses=[list(row) for row in reversed(ordered) if row[1] < row[2]][:3])


def collect(books, data, dates):
    blocks = {case: yearly(books, data["trials"][0]["accounts"], dates, case) for case in replay.CASES}
    result = []
    for year in sorted(blocks["base"]):
        days = [day for day in dates[1:] if day.startswith(year)]
        cases = {}
        for case in replay.CASES:
            pnl = blocks[case][year]
            money = {key: sum(v.values()) for key, v in pnl.items()}
            pairs = {f"{a}-{b}": difference(pnl[a], pnl[b]) for a, b in PAIRS}
            cases[case] = dict(cents=money, pairs=pairs)
        result.append(dict(start=days[0], end=days[-1], days=len(days), cases=cases))
    return result


def check_pair(item, gap):
    count, positive, negative = (item[k] for k in ("count", "positive", "negative"))
    if (any(type(v) is not int for v in (count, positive, negative)) or positive < 0 or negative > 0
            or positive + negative != gap or not 0 <= len(item["gains"]) + len(item["losses"]) <= count):
        raise ValueError("个股正负贡献未还原两组损益差")
    seen = set()
    for field, sign, amount in (("gains", 1, positive), ("losses", -1, negative)):
        entries = item[field]
        if len(entries) > 3 or bool(amount) != bool(entries):
            raise ValueError("个股贡献方向或数量不符")
        values = []
        for code, left, right in entries:
            if (not re.fullmatch(r"[0-9]{6}", code) or code in seen or type(left) is not int or type(right) is not int
                    or (left-right)*sign <= 0):
                raise ValueError("个股归因代码、方向或分币金额无效")
            seen.add(code)
            values.append((left-right)*sign)
        if values != sorted(values, reverse=True) or sum(values) > sign*amount:
            raise ValueError("主要股票贡献顺序或金额不符")


def validate(rows, parent, board):
    months = parent["months"]
    years = sorted({m["end"][:4] for m in months})
    if sum(row["days"] for row in rows) != parent["days"]:
        raise ValueError("自然年未覆盖全部交易日")
    ranges = {(w["start"], w["end"]): i for i, w in enumerate(parent["windows"])}
    for year, row in zip(years, rows, strict=True):
        section = [month for month in months if month["end"].startswith(year)]
        if (row["start"] != section[0]["start"] or row["end"] != section[-1]["end"] or row["days"] < 1
                or set(row["cases"]) != set(replay.CASES)):
            raise ValueError("自然年首末交易日或情景错位")
    for case, (capital, _, _) in replay.CASES.items():
        balances = dict.fromkeys(limits.RULES, verify.cents(capital))
        for row in rows:
            group = row["cases"][case]
            cents = group["cents"]
            if (set(cents) != set(limits.RULES) or set(group["pairs"]) != {f"{a}-{b}" for a, b in PAIRS}
                    or any(type(v) is not int for v in cents.values())):
                raise ValueError("自然年规则或配对不完整")
            for left, right in PAIRS:
                check_pair(group["pairs"][f"{left}-{right}"], cents[left]-cents[right])
            index = ranges.get((row["start"], row["end"]))
            for key, change in cents.items():
                if index is not None:
                    annual = board["paths"][case]["carry"][key]["net"][index]
                    if not isclose(annual, change / balances[key], abs_tol=1e-10, rel_tol=0):
                        raise ValueError("自然年与同区间连续年度不符")
                balances[key] += change
                if balances[key] <= 0:
                    raise ValueError("自然年权益非正")
        for key, end in balances.items():
            full = board["full"][key][case]["net"]
            if not isclose(full, end/verify.cents(capital)-1, abs_tol=1e-10, rel_tol=0):
                raise ValueError("自然年损益未能还原全期收益")
