"""Attribute each funded close against a CSI 300 exposure with matching trading times."""

import json
import sqlite3
from collections import defaultdict
from itertools import pairwise
from math import fsum, isclose
from statistics import fmean

from ..research_panel import valid_bar
from ..risk_factors import BENCHMARK
from . import cross_position_ledger as ledger
from . import cross_regime_report as regimes
from .account_risk import drawdowns
from .cross_enrollment import finite
from .engine import SHANGHAI, money

STAGES = ("buy", "carry", "sell")
PARTS = ("cash", "timing", *STAGES, "fees", "slippage")
RATES = ("net", "index", "excess", "control", "gap", *PARTS)
MIN_DAYS = 20
MIN_ACTIVE = 10
DATA_ERRORS = (
    OSError,
    sqlite3.Error,
    AttributeError,
    KeyError,
    IndexError,
    TypeError,
    ArithmeticError,
    json.JSONDecodeError,
)


def verified(root, store, info, phase, sample, unavailable, cutoff, *, signal=None):
    """The only common input to retrospective diagnostics and development-only feedback."""
    if signal is not None and any(sample.get(k) != signal.get(k) for k in ("start", "end", "days")):
        raise ValueError("信号与整手撮合的区间不一致")
    execution = {phase: sample, "unavailableDates": unavailable}
    window = regimes.history(execution, phase, info["capital"])
    days, _, events, _, _ = window
    if days[-1] > cutoff.astimezone(SHANGHAI).date().isoformat():
        raise ValueError("区间结束日期晚于核对日期")
    marks, rebuilt = ledger.read(root, info["job"], info["family"], phase, sample, events[0])
    if store is None:
        raise ValueError("未连接沪深 300 开收盘资料")
    index = store.research_prices({BENCHMARK}, days[0], days[-1], as_of=cutoff).get(BENCHMARK, {})
    return daily(window, marks, index), index, rebuilt


def align_index(days, levels, prices):
    """Never splice a current opening into a different historical benchmark path."""
    bars = [prices.get(day) for day in days]
    if not all(isinstance(b, (list, tuple)) and len(b) >= 4 and valid_bar(b, True) for b in bars):
        raise ValueError("沪深 300 开盘或收盘资料不完整")
    for bar, value in zip(bars, levels, strict=True):
        if not finite(value) or value <= 0 or not isclose(bar[1] / bars[0][1], value, rel_tol=1e-9):
            raise ValueError("沪深 300 开收盘序列与原研究基准不符")
    return bars


def fills_by_stock(orders):
    fills = defaultdict(list)
    for event in orders:
        if event["action"] != "成交":
            continue
        if not finite(event.get("executionOpen")) or event["executionOpen"] <= 0:
            raise ValueError("缺少实际成交的开盘参考价，无法分离滑点")
        if event["at"][11:16] not in ("09:30", "09:35"):
            raise ValueError("存在开盘窗口以外的成交")
        fills[event["code"]].append(event)
    return fills


def trade_amount(orders):
    # Match the engine's per-fill rounding even for a partial sale or a price with four decimals.
    reference = fsum(money(o["executionOpen"] * o["quantity"]) for o in orders)
    actual = fsum(money(o["price"] * o["quantity"]) for o in orders)
    return (
        sum(o["quantity"] for o in orders),
        money(reference),
        money(actual),
        money(fsum(o["fee"] for o in orders)),
    )


def stock_slices(previous, current, orders, market, overnight, intraday):
    """Attribute the sold part of the prior lot only through the open. Buys start at that open."""
    fills = fills_by_stock(orders)
    for code in sorted(previous["holdings"].keys() | current["holdings"].keys() | fills.keys()):
        before = previous["holdings"].get(code, 0)
        after = current["holdings"].get(code, 0)
        events = fills[code]
        if len({o["executionOpen"] for o in events}) > 1:
            raise ValueError("同股同日开盘参考价不一致")
        buys, buy, paid, buy_fee = trade_amount([o for o in events if o["side"] == "BUY"])
        sales, sale, received, sell_fee = trade_amount([o for o in events if o["side"] == "SELL"])
        kept = before - sales
        if kept < 0 or kept + buys != after:
            raise ValueError("不能用当日买入股数平仓，或收盘股数不符")
        opening = previous["positionValues"].get(code, 0)
        closing = current["positionValues"].get(code, 0)
        income = current["earnedCash"].get(code, 0)
        sold_basis = money(opening * sales / before) if sales else 0
        sold_income = money(income * sales / before) if sales else 0
        acquired = money(closing * buys / after) if buys else 0
        pieces = (
            ("buy", buys, buy, acquired - buy, intraday, 0, buy_fee, buy - paid),
            ("sell", sales, sold_basis, sale - sold_basis, overnight, sold_income, sell_fee, received - sale),
            (
                "carry",
                kept,
                opening - sold_basis,
                closing - acquired - opening + sold_basis,
                market,
                income - sold_income,
                0,
                0,
            ),
        )
        for stage, shares, basis, change, reference, dividend, fees, slippage in pieces:
            if not shares:
                continue
            basis, gross = money(basis), money(change + dividend)
            if basis <= 0:
                raise ValueError("持仓或成交金额缺失")
            yield {
                "code": code,
                "stage": stage,
                "shares": shares,
                "basis": basis,
                "reference": reference,
                "executionOpen": events[0]["executionOpen"] if stage != "carry" else None,
                "gross": gross,
                "edge": gross - basis * reference,
                "income": money(dividend),
                "fees": fees,
                "slippage": money(slippage),
                "new": stage == "buy" and not before,
            }


def explain(previous, current, orders, prior_index, bar, opening, closing):
    market = bar[1] / prior_index - 1
    overnight, intraday = bar[0] / prior_index - 1, bar[1] / bar[0] - 1
    stocks = list(stock_slices(previous, current, orders, market, overnight, intraday))
    invested = fsum(previous["positionValues"].values())
    amounts = {k: fsum(s["basis"] for s in stocks if s["stage"] == k) for k in STAGES}
    parts = {
        "cash": (invested - opening) * market,
        "timing": amounts["buy"] * intraday + amounts["sell"] * (overnight - market),
        **{k: fsum(s["edge"] for s in stocks if s["stage"] == k) for k in STAGES},
        "fees": -money(fsum(s["fees"] for s in stocks)),
        "slippage": money(fsum(s["slippage"] for s in stocks)),
    }
    net = money(closing - opening)
    excess = net - opening * market
    if not isclose(fsum(parts.values()), excess, abs_tol=1e-6, rel_tol=0):
        raise ValueError("分项与当日扣费权益变动不符")
    return {
        "opening": opening,
        "closing": closing,
        "net": net,
        "index": opening * market,
        "excess": excess,
        "overnight": overnight,
        "session": intraday,
        "parts": parts,
        "stocks": stocks,
        "exposure": invested / opening,
        "fills": sum(o["action"] == "成交" for o in orders),
        "missed": sum(o["action"] == "未成交" for o in orders),
    }


def daily(window, marks, prices):
    days, (main, control), events, (capital, _), levels = window
    bars = align_index(days, levels, prices)
    if any(
        len(leg) != len(days) or leg[0] != 1 or not all(finite(v) and v > 0 for v in leg)
        for leg in (main, control)
    ):
        raise ValueError("策略或对照净值无有效期初与连续收盘")
    rows = []
    for i, (prior, day) in enumerate(pairwise(days)):
        start, end = money(main[i] * capital), money(main[i + 1] * capital)
        if start <= 0 or end <= 0:
            raise ValueError("缺少有效账户权益")
        row = explain(marks[prior], marks[day], events[0][i], bars[i][1], bars[i + 1], start, end)
        # For comparison, use the control's own prior equity. Never borrow the strategy's cash.
        peer = control[i + 1] / control[i] - 1
        rates = {k: row[k] / start for k in ("net", "index", "excess")}
        rates.update({k: v / start for k, v in row["parts"].items()})
        row.update(signal=prior, day=day, rates={**rates, "control": peer, "gap": rates["net"] - peer})
        rows.append(row)
    return rows


def stage_stats(rows, stage):
    amounts = []
    count = 0
    for row in rows:
        parts = [s for s in row["stocks"] if s["stage"] == stage]
        count += len(parts)
        amounts.append(fsum(s["basis"] for s in parts) / row["opening"])
    edge = fsum(r["rates"][stage] for r in rows)
    total = fsum(amounts)
    return {
        "stockDays": count,
        "days": sum(v > 0 for v in amounts),
        "weight": total / len(rows),
        "perUnit": edge / total if total else None,
    }


def summarize(rows):
    if not rows:
        raise ValueError("区间内没有完整收益日")
    base, capital = rows[0]["signal"], rows[0]["opening"]
    path = [(r["day"], r["closing"]) for r in rows]
    means = {k: fmean(r["rates"][k] for r in rows) for k in RATES}
    return {
        "base": base,
        "end": path[-1][0],
        "days": len(rows),
        "active": sum(bool(r["stocks"]) for r in rows),
        "mean": means,
        "opening": capital,
        "closing": path[-1][1],
        "net": path[-1][1] / capital - 1,
        "pnl": money(path[-1][1] - capital),
        "fees": -money(fsum(r["parts"]["fees"] for r in rows)),
        "slippage": money(fsum(r["parts"]["slippage"] for r in rows)),
        "exposure": fmean(r["exposure"] for r in rows),
        "fills": sum(r["fills"] for r in rows),
        "missed": sum(r["missed"] for r in rows),
        "drawdown": drawdowns(path, capital, base)["maximum"],
        "stages": {stage: stage_stats(rows, stage) for stage in STAGES},
    }


def stage_change(a, b):
    """The per-unit effect is unidentified if either period has no exposure."""
    left, right = a["perUnit"], b["perUnit"]
    if left is None or right is None:
        return {"reason": "至少一段没有对应持仓或成交"}
    return {
        "weight": (b["weight"] - a["weight"]) * (left + right) / 2,
        "perUnit": (right - left) * (a["weight"] + b["weight"]) / 2,
    }


def contrast(a, b):
    difference = {key: b["mean"][key] - a["mean"][key] for key in RATES}
    if not isclose(fsum(difference[k] for k in PARTS), difference["excess"], abs_tol=1e-12):
        raise ValueError("区间日均超额与七项差额不一致")
    reason = None
    if not min(a["active"], b["active"]):
        reason = "至少一段全程空仓，不能从现金表现判断选股变化"
    elif min(a["days"], b["days"]) < MIN_DAYS:
        reason = f"至少一段不足 {MIN_DAYS} 个收益日"
    elif min(a["active"], b["active"]) < MIN_ACTIVE:
        reason = f"至少一段持仓或成交不足 {MIN_ACTIVE} 日"
    return {
        "delta": difference,
        "stages": {k: stage_change(a["stages"][k], b["stages"][k]) for k in STAGES},
        "reason": reason,
        "drag": min(PARTS, key=difference.get) if not reason and difference["excess"] < -1e-12 else None,
    }
