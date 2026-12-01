"""Construct a common portfolio from frozen strategy sleeves at a selected close."""

from collections import defaultdict
from math import floor

from .desk_replay import equity, replay, shares
from .engine import (
    COMMISSION_RATE,
    MIN_COMMISSION,
    SELL_TAX,
    SLIPPAGE,
    money,
    sellable_shares,
)
from .investment_budget import target_shares
from ..portfolio_allocation import AllocationUnavailable, risk_allocation
from . import portfolio_evaluation as ev, portfolio_factor_model as factors

METHODS = ("STRATEGY", "EQUAL", "RISK_PARITY", "MIN_VARIANCE")


def estimate_cost(delta, price):
    if not delta:
        return 0.0
    value = abs(delta) * price
    return money(
        max(MIN_COMMISSION, value * COMMISSION_RATE)
        + value * (SLIPPAGE + (SELL_TAX if delta < 0 else 0))
    )


def bounded_weights(raw, method, cov, scores, sectors, q, reasons):
    chosen = sorted(c for c, w in raw.items() if w > 0)
    total = sum(raw.values())
    if not chosen:
        return {}, None
    if method == "STRATEGY":
        weights = {c: raw[c] for c in chosen}
    elif method == "EQUAL":
        weights = dict.fromkeys(chosen, total / len(chosen))
    else:
        if not set(chosen) <= cov.keys():
            return {}, "历史样本不足以优化全部目标股票"
        try:
            optimized = risk_allocation([[cov[c][k] for k in chosen] for c in chosen], method, total)
        except AllocationUnavailable as exc:
            return {}, str(exc)
        weights = dict(zip(chosen, optimized))

    def reduce(group, factor, reason):
        for c in group:
            if weights[c] > 0:
                weights[c] *= factor
                reasons[c].append(reason)

    for c in chosen:
        if weights[c] > q.stockCap:
            reduce([c], q.stockCap / weights[c], "单股上限")
    for sector in sorted({sectors[c] for c in chosen}):
        group = [c for c in chosen if sectors[c] == sector]
        exposure = sum(weights[c] for c in group)
        cap = q.industry_limit(sector)
        if exposure > cap:
            reduce(group, cap / exposure, "行业上限" if sector not in q.industryCaps else sector + "专项上限")
    model = ev.risk(weights, cov, scores)
    if model["momentum"] is None or model["vol"] is None:
        return {}, "缺少历史风险或动量样本，维持当前持仓"
    tilt = model["momentum"]
    if abs(tilt) > q.momentumCap:
        same = [c for c in chosen if scores[c] * tilt > 0]
        tilt_side = sum(abs(scores[c]) * weights[c] for c in same)
        reduce(same, 1 - (abs(tilt) - q.momentumCap) / tilt_side, "动量暴露上限")
    vol = ev.risk(weights, cov, scores)["vol"]
    if vol and vol > q.riskCap:
        reduce(chosen, q.riskCap / vol, "年化风险预算")
    return weights, None


def size_plan(stocks, desired, blocked, cash, nav, q, reasons):
    """Net at the security, finance purchases from available cash and permitted sales."""
    targets, deltas, charges = {}, {}, {}
    for code, row in stocks.items():
        price, held = row["price"], row["shares"]
        lot = 200 if code.startswith(("688", "689")) else 100
        goal = (
            target_shares(code, desired.get(code, 0), nav, price)
            if price and not blocked
            else held
        )
        portion = (goal - held) * q.fraction
        # Whole lots for partial reductions; allow a full odd-lot liquidation.
        delta = -(held) if goal == 0 and q.fraction == 1 else int(portion / lot) * lot
        if row["stale"]:
            if delta:
                reasons[code].append("缺当日收盘")
            delta = 0
        if delta < -row["sellable"]:
            delta = -row["sellable"]
            reasons[code].append("T+1 冻结")
        capacity = floor((row["dailyVolume"] or 0) * q.participation / lot) * lot
        if abs(delta) > capacity:
            reasons[code].append(
                "流动性额度" if row["dailyVolume"] is not None else "缺实测日量"
            )
            delta = capacity if delta > 0 else -capacity
        if delta < 0 and -delta != held:
            delta = -((-delta) // lot * lot)
        if goal != held and delta == 0 and q.fraction and not reasons[code]:
            reasons[code].append("整手门槛")
        if not goal and desired.get(code, 0) > 0 and not blocked and not held:
            reasons[code].append("目标不足一手")
        targets[code] = held
        deltas[code] = delta
    for code in sorted(
        stocks, key=lambda c: (deltas[c] > 0, -abs(deltas[c]) * stocks[c]["price"], c)
    ):
        delta, price = deltas[code], stocks[code]["price"]
        if delta < 0 and cash - delta * price < estimate_cost(delta, price):
            reasons[code].append("卖出所得不足支付费用")
            delta = 0
        if delta > 0:
            lot = 200 if code.startswith(("688", "689")) else 100
            affordable = min(delta, int(cash / (price * (1 + SLIPPAGE)) / lot) * lot)
            while (
                affordable
                and money(affordable * price + estimate_cost(affordable, price)) > cash
            ):
                affordable -= lot
            if affordable < delta:
                reasons[code].append("可用现金")
            delta = affordable
        cost = estimate_cost(delta, price)
        targets[code] += delta
        charges[code] = cost
        cash = money(cash - delta * price - cost)
    return targets, charges, cash


def assemble(sources, q, at, budgets, closes, volumes, sectors):
    day = at[:10]
    sleeves, marks = replay(sources, budgets, q, sleeves_at=at)
    total = money(sum(equity(s["book"], marks) for s in sleeves))
    cash = money(sum(s["book"]["cash"] for s in sleeves))
    stocks, capital = {}, []
    for s in sleeves:
        source, book, weights = s["source"], s["book"], s["weights"]
        nav = equity(book, marks)
        requested = sum(s["requested"].values())
        capital.append(
            dict(
                version=source["version"],
                name=source["name"],
                capital=s["start"],
                equity=nav,
                cash=book["cash"],
                receivable=book.get("dividendReceivable", 0),
                completion=sum(s["filled"].values()) / requested if requested else None,
                fees=book["fees"],
                weight=nav / total,
            )
        )
        for c in sorted(
            set(book["positions"]) | {c for c, w in weights.items() if w > 0}
        ):
            row = stocks.setdefault(
                c,
                dict(
                    code=c,
                    sector=sectors.get(c, ev.UNKNOWN),
                    shares=0,
                    sellable=0,
                    raw=0,
                    legs=[],
                    price=marks.get(c, 0),
                    stale=c not in closes[day],
                    dailyVolume=ev.liquidity(volumes, c, day),
                ),
            )
            held = shares(book, c)
            w = weights.get(c, 0)
            target = target_shares(c, w, nav, row["price"]) if row["price"] else None
            row["legs"].append(
                dict(
                    version=source["version"],
                    held=held,
                    target=target,
                    weight=w,
                    delta=target - held if target is not None else None,
                )
            )
            row["shares"] += held
            row["sellable"] += sellable_shares(book["positions"].get(c, {}), day)
            row["raw"] += nav * w / total
    for c, row in stocks.items():
        row["current"] = row["shares"] * row["price"] / total
        legs = [x["delta"] for x in row["legs"] if x["delta"] is not None]
        row["offset"] = min(
            sum(v for v in legs if v > 0), sum(-v for v in legs if v < 0)
        )
        row["netIntent"] = sum(legs) if len(legs) == len(row["legs"]) else None
    for sleeve in capital:
        orders = [
            (row, leg["delta"])
            for row in stocks.values()
            for leg in row["legs"]
            if leg["version"] == sleeve["version"] and leg["delta"]
        ]
        sleeve["buyValue"] = money(sum(row["price"] * d for row, d in orders if d > 0))
        sleeve["sellValue"] = money(
            sum(row["price"] * -d for row, d in orders if d < 0)
        )
        sleeve["liquidityDays"] = (
            max(
                (abs(d) / (row["dailyVolume"] * q.participation) for row, d in orders),
                default=0,
            )
            if all(row["dailyVolume"] for row, d in orders)
            else None
        )
    return stocks, capital, total, cash


def analyze(sources, q, path, store=None):
    common = sorted(set.intersection(*(set(s["frames"]) for s in sources)))
    if not common:
        raise ValueError("策略之间没有共同的冻结行情")
    known = []
    for s in sources:
        selections = [
            d["at"]
            for d in s["history"]["decisions"]
            if not d.get("skipped") and d["at"] in s["frames"] and d["at"] >= common[0]
        ]
        if not selections:
            raise ValueError("所选策略缺少可用的历史目标")
        known.append(min(selections))
    ends = {at[:10]: at for at in common if at[11:16] == "15:00" and at >= max(known)}
    dates = list(ends)
    if not dates:
        raise ValueError("没有可分析的共同收盘时点")
    day = q.date or dates[max(0, len(dates) - 2)]
    if day not in ends:
        raise ValueError("所选日期不在组合可用的收盘区间内")
    at = ends[day]
    first = money(q.capital * q.split / 100) if len(sources) > 1 else q.capital
    budgets = [first, money(q.capital - first)] if len(sources) > 1 else [first]
    codes = set().union(*(s["codes"] for s in sources))
    pool = set()
    for source in sources:
        entries = [e for e in source["history"]["universeTimeline"] if e["at"] <= at]
        if entries:
            pool.update(max(entries, key=lambda e: e["at"])["codes"])
        for d in source["history"]["decisions"]:
            if d["at"] <= at:
                codes.update(d["targets"])
        for plan in source["history"].get("plans", []):
            if plan["at"] <= at:
                codes.update(plan["legs"])
    if not pool:
        raise ValueError("所选日期没有已登记的股票池")
    codes.update(pool)
    closes, actions, volumes = ev.sessions(sources, codes)
    sectors = ev.sectors_as_of(path, day, codes)
    stocks, capital, nav, cash = assemble(
        sources, q, at, budgets, closes, volumes, sectors
    )
    raw = {c: r["raw"] for c, r in stocks.items()}
    current = {c: r["current"] for c, r in stocks.items()}
    cov, scores, model = factors.fit(stocks, pool, sectors, closes, actions, day, q, path, store)
    benchmark = dict.fromkeys(pool, 1 / len(pool))
    if q.benchmark == "FIRST":
        # Rebuild the first sleeve's effective targets including intervening risk reductions.
        benchmark = {}
        for c, r in stocks.items():
            for leg in r["legs"]:
                if leg["version"] == sources[0]["version"]:
                    benchmark[c] = leg["weight"]
    before = factors.estimate(current, cov, scores, model)
    methods = []
    end = next((d for d in sorted(closes) if d > day), None)
    for method in METHODS:
        reasons = defaultdict(list)
        desired, blocked = bounded_weights(
            raw, method, cov, scores, sectors, q, reasons
        )
        targets, fees, remaining = size_plan(
            stocks, desired, blocked, cash, nav, q, reasons
        )
        cost = money(sum(fees.values()))
        after_cost_equity = money(nav - cost)
        values = {c: targets[c] * row["price"] for c, row in stocks.items()}
        final = {c: amount / after_cost_equity for c, amount in values.items()}
        # Attribution and traded notional use the same pre-trade capital as the benchmark.
        opening_weights = {c: amount / nav for c, amount in values.items()}
        risk = ev.risk(final, cov, scores)
        sector_rows = []
        for sector in sorted(set(r["sector"] for r in stocks.values())):
            members = [c for c in stocks if sectors[c] == sector]
            sector_rows.append(
                dict(
                    name=sector,
                    current=sum(current[c] for c in members),
                    weight=sum(final[c] for c in members),
                    contribution=sum(risk["contributions"].get(c, 0) for c in members)
                    if risk["vol"] is not None
                    else None,
                )
            )
        flags = []
        if any(w > q.stockCap + 1e-8 for w in final.values()):
            flags.append("单股上限")
        if any(r["weight"] > q.industry_limit(r["name"]) + 1e-8 for r in sector_rows):
            flags.append("行业上限")
        if risk["vol"] is not None and risk["vol"] > q.riskCap + 1e-8:
            flags.append("年化风险预算")
        if (
            risk["momentum"] is not None
            and abs(risk["momentum"]) > q.momentumCap + 1e-8
        ):
            flags.append("动量暴露上限")
        metrics = dict(
            equity=after_cost_equity,
            method=method,
            weight=sum(final.values()),
            cash=remaining,
            cost=cost,
            vol=risk["vol"],
            momentum=risk["momentum"],
            blocked=blocked,
            breaches=flags,
            turnover=sum(abs(opening_weights[c] - current[c]) for c in stocks),
        )
        methods.append(metrics)
        if method == q.method:
            comparison = dict(model=factors.description(model, cov, current, raw), actual=before,
                              desired=None if blocked else factors.estimate(desired, cov, scores, model),
                              target=factors.estimate(final, cov, scores, model))
            chosen = metrics
            rows = [
                dict(
                    **row,
                    target=targets[c],
                    weight=final[c],
                    delta=targets[c] - row["shares"],
                    desired=desired.get(c, 0) if not blocked else None,
                    cost=fees[c],
                    reasons=reasons[c],
                    risk=risk["contributions"].get(c, 0)
                    if risk["vol"] is not None
                    else None,
                    priorRisk=before["contributions"].get(c, 0)
                    if before["vol"] is not None
                    else None,
                )
                for c, row in stocks.items()
            ]
            groups = sector_rows
            after = ev.attribution(
                opening_weights,
                benchmark,
                sectors,
                closes,
                actions,
                day,
                end,
                cost / nav,
            )
    prior = ev.attribution(current, benchmark, sectors, closes, actions, day, end)
    return dict(
        day=day,
        dates=dates,
        at=at,
        equity=nav,
        cash=cash,
        receivable=money(sum(s["receivable"] for s in capital)),
        capital=capital,
        pool=sorted(pool),
        stocks=sorted(rows, key=lambda r: (-max(r["raw"], r["current"]), r["code"])),
        sectors=groups,
        before=before,
        comparison=comparison,
        rawRisk=ev.risk(raw, cov, scores),
        selected=chosen,
        methods=methods,
        offset=sum(r["offset"] for r in rows),
        overlap=sum(sum(l["weight"] > 0 for l in r["legs"]) > 1 for r in rows),
        classified=sum(sectors[c] != ev.UNKNOWN for c in pool),
        attribution=dict(current=prior, proposed=after),
    )
