"""Deterministic five-minute rules shared by historical replay and forward accounts."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite
from statistics import fmean, pstdev
from typing import Callable, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from finscope_market_data.forecast.trading_calendar import previous_session
from .actions import apply_entitlements

SHANGHAI = ZoneInfo("Asia/Shanghai")
INTERVAL = timedelta(minutes=5)
EXPIRED_ORDER_REASON = "委托超过两个五分钟窗口或已跨日"
LEGACY_ENGINE = "cn-paper-5m-v1"
ENGINE = "cn-paper-5m-v2"
RANKED_CASH_ENGINE = "cn-paper-ranked-5m-v3"
RANKED_ENGINE = "cn-paper-ranked-5m-v4"


class Term(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    feature: Literal["momentum", "volatility", "volumeSurprise", "closeLocation"]
    window: int = Field(ge=2, le=48)
    weight: float = Field(ge=-10, le=10)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(min_length=1, max_length=80)
    hypothesis: str = Field(min_length=1, max_length=600)
    terms: list[Term] = Field(min_length=1, max_length=4)
    entry: float = Field(ge=-20, le=20)
    exit: float = Field(ge=-20, le=20)
    slots: int = Field(ge=1, le=10)
    minimumHoldSessions: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def check(self):
        if self.exit >= self.entry or not any(t.weight for t in self.terms):
            raise ValueError("卖出阈值须低于买入阈值，因子权重不能全为零")
        return self


@dataclass(frozen=True)
class EntryAllocation:
    """Independent research controls for the native ranked-entry rule."""

    holdings: int
    candidate_limit: int
    budget_weight: float
    priority: Callable[[datetime, str], str] | None = None
    blocked_buys: frozenset[str] = frozenset()
    entry_scores: dict[str, float] | None = None


def score_parts(rule, history):
    parts = []
    for term in rule.terms:
        series = history[-(term.window + 1):]
        if len(series) <= term.window:
            return None
        last = series[-1]
        if term.feature == "momentum":
            value = last.close / series[0].close - 1
        elif term.feature == "volatility":
            value = pstdev(b.close / a.close - 1 for a, b in zip(series, series[1:]))
        elif term.feature == "volumeSurprise":
            base = fmean(b.volume for b in series[:-1])
            if base <= 0:
                return None
            value = last.volume / base - 1
        else:
            high = max(b.high for b in series[1:])
            low = min(b.low for b in series[1:])
            value = (last.close - low) / (high - low) - 0.5 if high > low else 0
        parts.append(term.weight * value)
    return parts


def score(rule, history):
    parts = score_parts(rule, history)
    return round(sum(parts), 8) if parts is not None else None


def ranked_codes(scores, *, entry=None, entry_scores=None):
    """Change only the order of qualifying names. Original scores still govern entry and exit."""
    ranking = sorted((c for c in scores if scores[c] is not None), key=lambda c: (-scores[c], c))
    if entry_scores is not None:
        eligible = [c for c in ranking if scores[c] >= entry]
        ranking[:len(eligible)] = sorted(eligible, key=lambda c: (-entry_scores[c], c))
    return ranking


def money(x):
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def new_book(capital):
    return dict(cash=capital, positions={}, pending=[], anchors={}, equity=capital,
                fills=0, fees=0.0, realized=0.0, last=None)


def has_matching_window(available):
    # Matching needs an entire five-minute bar after publication, closing within ten minutes.
    clock = available.astimezone(SHANGHAI).time()
    # First bar ends at 09:35 / 13:05. Last bar opens at 11:25 / 14:55.
    return time(9, 25) <= clock <= time(11, 25) or time(12, 55) <= clock <= time(14, 55)


def unfilled_reason(order, bar, end):
    available = datetime.fromisoformat(order["available"])
    if available.date() != end.date() or end - available > 2 * INTERVAL:
        return EXPIRED_ORDER_REASON
    if bar.volume <= 0:
        return "行情无成交量"
    if bar.high == bar.low:
        return "一字线，无法确认可成交"
    return None


COMMISSION_RATE = 0.0003
MIN_COMMISSION = 5
SELL_TAX = 0.0005
SLIPPAGE = 0.0005


def trading_lot(code):
    return 200 if code.startswith(("688", "689")) else 100


def one_lot_cost(code, close):
    gross = close * (1 + SLIPPAGE) * trading_lot(code)
    return gross + max(MIN_COMMISSION, gross * COMMISSION_RATE)


def sellable_shares(position, day):
    return sum(q for bought, q in position.get("lots", []) if bought < day)


def minimum_hold_ready(position, today, sessions):
    cutoff = today
    for _ in range(sessions):
        cutoff = previous_session(cutoff)
        if cutoff is None:
            return False
    return all(day <= cutoff.isoformat() for day, qty in position["lots"] if qty)


def position_details(book, end):
    today = end.date().isoformat()
    details = {}
    for code, position in book["positions"].items():
        lots = position["lots"]
        shares = sum(q for _, q in lots)
        sellable = sellable_shares(position, today)
        first = min((d for d, q in lots if q and d <= today), default=None)
        details[code] = dict(shares=shares, sellable=sellable, frozen=shares - sellable,
                             averageCost=position["cost"] / shares if shares else None,
                             oldestLotDate=first, holdingCalendarDays=(end.date() - datetime.fromisoformat(first).date()).days if first else None)
    return details


def execute(book, order, bar, end, *, participation=0.05, extra_slippage=0., liquidity_left=None, approve=None):
    code, side = order["code"], order["side"]
    reason = unfilled_reason(order, bar, end)
    if reason:
        return {**order, "action": "未成交", "reason": reason}
    slippage = SLIPPAGE + extra_slippage
    adjusted = bar.open * (1 + slippage if side == "BUY" else 1 - slippage)
    price = round(min(bar.high, max(bar.low, adjusted)), 4)
    return execute_priced(book, order, bar.open, price, end, int(bar.volume * participation),
                          liquidity_left=liquidity_left, approve=approve,
                          capacity_reason=f"本根成交量的 {participation:.0%} 不足一个交易单位")


def execute_priced(book, order, opening, price, end, capacity, *, capacity_reason, liquidity_left=None, approve=None):
    code, side = order["code"], order["side"]
    lot = trading_lot(code)
    pos = book["positions"].get(code, {})
    capacity = capacity // lot * lot
    if liquidity_left is not None:
        capacity = min(capacity, liquidity_left // lot * lot)
    if side == "BUY":
        planned = "planAt" in order
        budget = book["cash"] if planned else min(book["cash"], order["budget"])
        quantity = min(capacity, order.get("maxShares", capacity), int(budget / price) // lot * lot)
        while quantity and money(quantity * price + max(MIN_COMMISSION, quantity * price * COMMISSION_RATE)) > budget:
            quantity -= lot
    else:
        quantity = min(capacity, order.get("maxShares", capacity), sellable_shares(pos, end.date().isoformat()))
    if quantity <= 0:
        reason = "可用资金不足一个交易单位" if side == "BUY" else "T+1 限制，可卖股数为零"
        if capacity <= 0:
            reason = capacity_reason
        return {**order, "action": "未成交", "reason": reason}
    gross = money(quantity * price)
    fee = money(max(MIN_COMMISSION, gross * COMMISSION_RATE) + (gross * SELL_TAX if side == "SELL" else 0))
    if order.get("maxFeeBps") and fee * 10000 > gross * order["maxFeeBps"]:
        return {**order, "action": "未成交", "reason": "本笔佣金与印花税超过费率上限"}
    risk_limit = approve(quantity, price, fee) if approve else None
    if risk_limit:
        low, high = 0, quantity // lot
        while low + 1 < high:
            mid = (low + high) // 2
            value = money(mid * lot * price)
            commission = money(max(MIN_COMMISSION, value * COMMISSION_RATE))
            if approve(mid * lot, price, commission):
                high = mid
            else:
                low = mid
        if not low:
            return {**order, "action": "风控暂缓", "reason": risk_limit}
        quantity = low * lot
        gross = money(quantity * price)
        fee = money(max(MIN_COMMISSION, gross * COMMISSION_RATE))
    settle_fill(book, code, side, end.date().isoformat(), quantity, gross, fee)
    event = dict(**order, action="成交", price=price, quantity=quantity, fee=fee, executionOpen=opening)
    if risk_limit:
        event["riskLimit"] = risk_limit
    if "planAt" in order:
        event["stampTax"] = money(gross * SELL_TAX) if side == "SELL" else 0.
    return event


def settle_fill(book, code, side, day, quantity, gross, fee):
    """Book an already sized fill, including lot eligibility and the original rounding rules."""
    if side == "BUY":
        book["cash"] = money(book["cash"] - gross - fee)
        position = book["positions"].setdefault(code, dict(lots=[], cost=0))
        position["lots"].append([day, quantity])
        position["cost"] = money(position["cost"] + gross + fee)
    else:
        pos = book["positions"][code]
        total = sum(q for _, q in pos["lots"])
        cost = money(pos["cost"] * quantity / total)
        book["cash"] = money(book["cash"] + gross - fee)
        book["realized"] = money(book["realized"] + gross - fee - cost)
        if quantity == total:
            del book["positions"][code]
        else:
            remaining = quantity
            for entry in pos["lots"]:
                if entry[0] >= day:
                    continue
                sold = min(remaining, entry[1])
                entry[1] -= sold
                remaining -= sold
            pos["lots"] = [entry for entry in pos["lots"] if entry[1]]
            pos["cost"] = money(pos["cost"] - cost)
    book["fills"] += 1
    book["fees"] = money(book["fees"] + fee)


def mark_portfolio(book, histories, end, universe):
    marks = book.setdefault("marks", {})
    for code, bars in histories.items():
        price = bars[-1].close
        book["anchors"].setdefault(code, price)
        marks[code] = price
        if code in book["positions"]:
            book["positions"][code].update(price=price, pricedAt=end.isoformat())
    values = {code: pos["price"] * sum(q for _, q in pos["lots"]) for code,pos in book["positions"].items()}
    equity = money(book["cash"] + book.get("dividendReceivable", 0) + sum(values.values()))
    # Each original member keeps its benchmark weight during outages.
    reference = book.get("classicBenchmark") or universe
    benchmark = fmean(marks.get(c, book["anchors"].get(c, 1)) / book["anchors"].get(c, 1) for c in reference) if reference else 1.
    distributions = book.get("benchmarkDistributions")
    if distributions:
        benchmark = fmean((marks.get(c,1)*distributions.get(c,{}).get("shares",1) + distributions.get(c,{}).get("cash",0)) / book["anchors"].get(c,1) for c in reference) if reference else 1.
    book["stale"] = [code for code in universe if code not in histories]
    return values, equity, benchmark


def advance(book, rule, histories, end, available, capital, *, universe=None, decide=None, legacy=False, decision_clock=None,
            check_sellable=True, classic_exit=None, entry_allocation=None, ranked_engine=RANKED_ENGINE):
    """Only histories with a fresh closed bar may signal or fill."""
    universe = universe or list(histories)
    waiting = []
    events = []
    # Stable ordering retains the strategy's priority within each side.
    for code, bars in histories.items():
        apply_entitlements(book, code, getattr(bars[-1], "actions", []))
    orders = book["pending"] if legacy else sorted(book["pending"], key=lambda o: o["side"] != "SELL")
    for order in orders:
        if end - INTERVAL < datetime.fromisoformat(order["available"]):
            waiting.append(order)
        elif order["code"] not in histories:
            events.append(dict(order, action="未成交", reason="该股票行情缺失"))
        elif not legacy and getattr(histories[order["code"]][-1], "estimated_volume", False):
            events.append(dict(order, action="未成交", reason="缺少真实成交量"))
        else:
            events.append(execute(book, order, histories[order["code"]][-1], end))
    book["pending"] = waiting
    values, equity, benchmark = mark_portfolio(book, histories, end, universe)
    if decide is None:
        targets = None
        scores = {c: score(rule, histories[c]) if c in histories else None for c in universe}
    else:
        targets, scores = decide(histories, book, end, equity)
    explanations = book.pop("signalReasons", {})
    if targets is None and entry_allocation is not None and entry_allocation.entry_scores is not None:
        ranking = ranked_codes(scores, entry=rule.entry, entry_scores=entry_allocation.entry_scores)
    else:
        ranking = ranked_codes(scores)
    if decision_clock:
        available = decision_clock()
    pending_codes = {o["code"] for o in waiting}
    ranked = list(enumerate(ranking, 1))
    free = rank_limit = budget = 0
    check_entry_cash = targets is None and not legacy and ranked_engine in (RANKED_CASH_ENGINE, RANKED_ENGINE)
    window_open = not check_entry_cash or ranked_engine == RANKED_CASH_ENGINE or has_matching_window(available)
    window_blocks = []
    cash_blocks = {}
    if targets is None:
        if check_entry_cash:
            remaining_cash = money(book["cash"] - sum(o["budget"] for o in waiting if o["side"] == "BUY"))
        holding_limit = entry_allocation.holdings if entry_allocation is not None else rule.slots
        rank_limit = entry_allocation.candidate_limit if entry_allocation is not None else rule.slots
        budget = equity * entry_allocation.budget_weight if entry_allocation is not None else equity / rule.slots
        free = holding_limit - len(values) - sum(o["side"] == "BUY" for o in waiting)
        if entry_allocation is not None and entry_allocation.priority is not None:
            eligible = {code for rank, code in ranked if rank <= rank_limit and scores[code] >= rule.entry
                        and code not in values and code not in pending_codes}
            ranked.sort(key=lambda item: (0, entry_allocation.priority(end, item[1])) if item[1] in eligible else (1, item[0]))
    for rank, code in ranked:
        if code in pending_codes:
            continue
        value = scores[code]
        order_budget = budget
        if targets is not None:
            if code not in targets:
                continue
            delta = equity * targets[code] - values.get(code, 0)
            price = histories[code][-1].close
            lot = trading_lot(code)
            if abs(delta) < price * lot and not (targets[code] == 0 and code in values):
                continue
            order_budget = abs(delta)
            side = "BUY" if delta > 0 else "SELL"
            reason = explanations.get(code, f"策略目标仓位 {targets[code]:.1%}")
        elif code in values and value <= rule.exit:
            side = "SELL"
            sessions = getattr(rule, "minimumHoldSessions", None)
            if sessions and not minimum_hold_ready(book["positions"][code], end.date(), sessions):
                continue
            reason = classic_exit(code, value, scores, book, histories, end) if classic_exit else "得分降至退出阈值"
            if reason is None:
                continue
        elif code not in values and free > 0 and value >= rule.entry and rank <= rank_limit:
            if entry_allocation is not None and code in entry_allocation.blocked_buys:
                continue
            side, reason = "BUY", "排名进入目标范围并达到买入阈值"
        else:
            continue
        order = dict(code=code, side=side, reason=reason, score=value, rank=rank,
                     available=available.isoformat(), budget=money(order_budget))
        if code in explanations:
            order["signalReason"] = explanations[code]
        if targets is not None and side == "SELL" and targets[code] > 0:
            order["maxShares"] = int(abs(delta) / price) // lot * lot
        if side == "SELL" and check_sellable:
            sellable = sellable_shares(book["positions"][code], end.date().isoformat())
            if not sellable:
                continue
            order["maxShares"] = min(order.get("maxShares", sellable), sellable)
        if not window_open:
            window_blocks.append(code)
            continue
        if targets is None and side == "BUY":
            if check_entry_cash:
                order["budget"] = money(max(0, min(budget, remaining_cash)))
                minimum = money(one_lot_cost(code, histories[code][-1].close))
                if order["budget"] < minimum:
                    cash_blocks[code] = dict(budget=order["budget"], minimum=minimum)
                    continue
                remaining_cash = money(remaining_cash - order["budget"])
            free -= 1
        book["pending"].append(order)
        events.append(dict(**order, action="信号"))
    book.update(equity=equity, last=end.isoformat())
    point = dict(at=end.isoformat(), equity=equity, benchmark=money(benchmark * capital),
                cash=book["cash"], scores=scores, events=events, stale=book["stale"],
                holdings={c:sum(q for _,q in pos["lots"]) for c,pos in book["positions"].items()},
                reason="已检查持仓和入场条件" if ranking else "因子窗口数据不足")
    if check_entry_cash:
        point["rankedEngine"] = ranked_engine
    if window_blocks:
        point["orderWindowBlocks"] = window_blocks
        point["reason"] += "，委托有效期内没有完整的五分钟撮合窗口"
    if cash_blocks:
        point["entryCashBlocks"] = cash_blocks
        point["reason"] += f"，{len(cash_blocks)} 只候选的可用预算不足一手"
    return point


def synchronize_signals(book, point, available, *, require_window=False):
    """Use the final publication clock for new orders. A fixed entry has its own schedule."""
    signals = [event for event in point["events"] if event["action"] == "信号" and "entryAt" not in event]
    if not signals:
        return

    def key(order):
        return order["code"], order["side"], order["available"], order.get("planAt"), order.get("entryAt")

    fresh = {key(event) for event in signals}
    if require_window or point.get("rankedEngine") == RANKED_ENGINE:
        blocked = [e for e in signals if not has_matching_window(available or datetime.fromisoformat(e["available"]))]
    else:
        blocked = []
    if blocked:
        excluded = {key(event) for event in blocked}
        fresh -= excluded
        book["pending"] = [order for order in book["pending"] if key(order) not in excluded]
        # The rule comparison can already reference this list. Keep fills and earlier outcomes intact.
        point["events"][:] = [e for e in point["events"] if e["action"] != "信号" or key(e) not in excluded]
        for event in blocked:
            point.setdefault("orderWindowBlocks", []).append(event["code"])
            plan = book.get("rebalancePlan")
            if plan and event.get("planAt") == plan["at"]:
                plan["legs"][event["code"]]["reason"] = "等待下一时段的可成交窗口"
        point["reason"] += "，委托有效期内没有完整的五分钟撮合窗口"
    if available is None or not fresh:
        return
    for order in book["pending"] + signals:
        if key(order) in fresh:
            order["available"] = available.isoformat()


def valid_bar(bar):
    return (bar.frequency_minutes == 5 and bar.observed_at.tzinfo is not None
            and all(isfinite(x) for x in (bar.open, bar.close, bar.low, bar.high, bar.volume))
            and 0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
            and bar.volume >= 0)
