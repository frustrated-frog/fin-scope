"""Boundary checks and compact quotes for the independent, continuous-account audit."""
from dataclasses import replace
from math import isclose

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import early_prices, income_market, market, participation_notices, verify

REFERENCES = ("000300", "510300", "510880")


def state(groups, day):
    rows = {}
    for rule, cases in groups.items():
        rows[rule] = {}
        for name, path in cases.items():
            account = path.account
            close = account.curve[-1]
            positions = {c: vars(pos) for c, pos in account.positions.items()}
            if (path.orders or close["day"] != day or len(positions) != close["holdings"]
                    or any(getattr(account, k) != close[k] for k in ("cash", "equity", "receivable"))):
                raise ValueError(f"{day} 待执行委托或账户余额与收盘不符")
            rows[rule][name] = dict(cash=account.cash, equity=account.equity, receivable=account.receivable,
                                    holdings=len(positions), lots=sealed.digest(positions))
    return rows


def transfer(groups, quotes, day):
    """Change the data-source-specific action handling only after the previous close."""
    before = state(groups, day)
    paths = [path for cases in groups.values() for path in cases.values()]
    for path in paths:
        old = path.account
        if old.adjusted_marks or any(c not in quotes or verify.cents(p.mark) != quotes[c][0]
                                     for c, p in old.positions.items()):
            raise ValueError(f"{day} 交接持股缺少可复核的收盘价格")
    for path in paths:
        old = path.account
        current = participation_notices.CashReview(path.capital, friction=old.friction, audit=old.audit)
        current.cash, current.receivable, current.equity = old.cash, old.receivable, old.equity
        current.positions = old.positions
        current.curve, current.events, current.contributions = old.curve, old.events, old.contributions
        path.account = current
    if state(groups, day) != before:
        raise ValueError("持仓成本、批次或权益在资料衔接时发生变化")
    return before


def closing(tape, i):
    return {c: (verify.cents(q["close"]), int(q["volume"]))
            for c, q in zip(tape.codes, tape.bars[i], strict=True) if q["close"] > 0 and q["volume"] > 0}


def check_join(left, right, books, opening):
    if left.keys() != right.keys() or any(row[0] != right[c][0] for c, row in left.items()):
        raise ValueError("衔接日成交证券或收盘价格不一致")
    count = 0
    for group in books.values():
        for book in group.values():
            for event in book["orders"]:
                if event["day"] != opening or event["kind"] not in ("BUY", "SELL"):
                    continue
                code, size = event["code"], event["planned"]
                a, b = (source.get(code, (0, 0))[1] // 100 for source in (left, right))
                if min(size, a) != min(size, b):
                    raise ValueError(f"{opening} {code} 前日成交量来源改变容量约束")
                count += 1
    return dict(matched=len(left), differentVolume=sum(v[1] != right[c][1] for c, v in left.items()), checked=count)


def compact(tape, first, groups):
    """After execution, retain audit columns only for traded, rejected, or delivered securities."""
    used = set()
    for cases in groups.values():
        for path in cases.values():
            for event in path.account.events:
                if event["day"] > tape.days[first]:
                    used.add(event["code"])
                    if "target" in event:
                        used.add(event["target"])
            used.update(path.account.positions)
    return subset(tape, first, used)


def subset(tape, first, used):
    indices = [j for j, c in enumerate(tape.codes) if c in used]
    if len(indices) != len(used):
        raise ValueError("审计行情缺少成交或持仓代码")
    columns = list(early_prices.BAR.names)
    bars = tape.bars[columns][first:, indices].astype(early_prices.BAR, copy=False)
    return replace(tape, days=tape.days[first:], codes=tuple(tape.codes[i] for i in indices), bars=bars,
                   index=tape.index[first:], passive=tape.passive[first:], valuations={})


def references(left, right):
    series = {}
    for code in REFERENCES:
        head, tail = left[code], right[code]
        if any(not np.isfinite(v).all() or (v <= 0).any() for v in (head, tail)):
            raise ValueError(f"{code} 参照有缺失或无效价格")
        series[code] = np.r_[head / head[0], (tail[1:] / tail[0]) * (head[-1] / head[0])]
        if not isclose(series[code][-1] / series[code][len(head)-1], tail[-1] / tail[0], rel_tol=1e-12):
            raise ValueError(f"{code} 参照收益在交接时发生变化")
    return series


def audit_tape(left, right, closing_quotes, refs):
    day = left.days[-1]
    if day != right.days[0]:
        raise ValueError("跨期估值必须共用同一个交接日")
    days = (*left.days, *right.days[1:])
    if (any(a >= b for a, b in zip(days, days[1:]))
            or any(len(refs[c]) != len(days) for c in REFERENCES)):
        raise ValueError("行情或参照交易日错位")
    codes, bars = income_market.joined(left.codes, left.bars, right.codes, right.bars[1:])
    # The first new order may refer to a name not held at any earlier time.
    for j, code in enumerate(codes):
        if code in closing_quotes:
            bars["volume"][len(left.days)-1, j] = closing_quotes[code][1]
    actions = {k: v for k, v in left.actions.items() if k[0] <= day}
    actions.update((k, v) for k, v in right.actions.items() if k[0] > day)
    return market.Tape(days, codes, bars, refs["000300"], refs["510300"], actions, {},
                       dict(restored=left.sources["restored"]), right.exchanges)
