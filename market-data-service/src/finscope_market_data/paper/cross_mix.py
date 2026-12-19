"""Pair two independently funded, settled main strategies. Never pool cash or create orders."""

from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from math import fsum, isclose
from statistics import fmean

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..portfolio_statistics import PortfolioMoments, common_return_days
from . import cross_forward_review as forward
from . import forward_attribution
from .account_risk import drawdowns
from .cross_enrollment import finite
from .cross_position_ledger import funds_after, roll
from .engine import money

MIN_DAYS = 20
MIN_ACTIVE = 10
ACCOUNTS = ("left", "right", "combined")
AMOUNTS = ("carried", "traded", "other", "fees")
COUNTS = ("fills", "expired")


@dataclass(frozen=True)
class Series:
    info: dict
    closes: dict
    intervals: dict


def changes(prior, close, orders):
    holdings, flow = roll(prior["holdings"], orders)
    if holdings != close["holdings"]:
        raise ValueError("收盘股数不能由上日持仓与成交核平")
    opening = money(prior["cash"] + prior["receivable"])
    expected = funds_after(opening, prior["holdings"], flow, close.get("earnedCash", {}))
    if money(close["cash"] + close["receivable"]) != expected:
        raise ValueError(f"{close['at']} 现金与应收变动无法由成交、税费和已确认权益核平")
    fills = [o for o in orders if o["action"] == "成交"]
    touched = {o["code"] for o in fills}
    fees = money(fsum(o["fee"] for o in fills))
    net = money(close["equity"] - prior["equity"])
    report = forward_attribution.summarize([{**close, "events": orders}], prior, prior["equity"], net, fees)
    stocks = report["stocks"]
    carried = money(fsum(s["net"] for s in stocks if s["code"] not in touched))
    traded = money(fsum(s["net"] for s in stocks if s["code"] in touched))
    return {
        "carried": carried,
        "traded": traded,
        "other": money(net - carried - traded),
        "fees": fees,
        "fills": len(fills),
        "expired": sum(o.get("reason") == "开盘撮合窗口已过" for o in orders),
        "active": bool(prior["holdings"] or close["holdings"] or fills),
        "trades": forward.trades(orders),
    }


def series(info, days, equities, marks, events, levels):
    """Calculate changes before slicing. Positions already held at the common base must survive."""
    if len(days) < 2 or len(events) + 1 != len(days):
        raise ValueError("需要期初估值与至少一次实际结算")
    closes, intervals = {}, {}
    for i, (day, equity, index) in enumerate(zip(days, equities, levels, strict=True)):
        if not finite(index) or index <= 0:
            raise ValueError("沪深 300 收盘资料缺失")
        point = {**marks[day], "equity": equity, "at": day, "index": index}
        if not forward.valid_close(point) or min(point["cash"], point["receivable"]) < 0:
            raise ValueError("收盘估值、现金或持仓未核平")
        if i:
            previous = days[i - 1]
            if not consecutive_observed_sessions(date.fromisoformat(previous), date.fromisoformat(day)):
                raise ValueError("需要连续交易日，不能跨缺口计算收益")
            point.update(changes(closes[previous], point, events[i - 1]))
            intervals[day] = (previous, equity / closes[previous]["equity"] - 1)
        closes[day] = point
    return Series({**info, "base": days[0], "end": days[-1]}, closes, intervals)


def common(a, b, *, since=None):
    if a.info["job"] == b.info["job"]:
        raise ValueError("请选择两个独立研究")
    if any(a.info[k] != b.info[k] for k in ("phase", "source")):
        raise ValueError("须使用相同阶段与撮合来源")
    common_days = common_return_days(a.intervals, b.intervals)
    if since is not None:
        common_days = [d for d in common_days if a.intervals[d][0] >= since]
    if not common_days:
        raise ValueError("没有共同的完整收益日")
    base = a.intervals[common_days[0]][0]
    if since is not None and base != since:
        raise ValueError("缺少预先确定的观察起点")
    days = [base, *common_days]
    for prior, day in pairwise(days):
        if a.intervals[day][0] != prior:
            raise ValueError("共同区间出现缺口")
        x, y = (leg.closes[day]["index"] / leg.closes[base]["index"] for leg in (a, b))
        # Forward benchmark ledgers are recorded in cents on an independent 100,000 CNY base.
        tolerance = 4e-7 if a.info["source"] == "forward" else 1e-9
        if not isclose(x, y, rel_tol=tolerance, abs_tol=tolerance):
            raise ValueError(f"{day} 两份账本的沪深 300 收益不一致")
    return days


def holdings(a, b):
    x, y = a["holdings"], b["holdings"]
    names = x.keys() | y.keys()
    shared = x.keys() & y.keys()
    rows = []
    for c in sorted(names):
        av, bv = a["positionValues"].get(c, 0), b["positionValues"].get(c, 0)
        if c in shared and not isclose(av / x[c], bv / y[c], rel_tol=0.0, abs_tol=0.01 / x[c] + 0.01 / y[c]):
            raise ValueError("同一证券的收盘估值不一致")
        rows.append(
            {
                "code": c,
                "left": x.get(c, 0),
                "right": y.get(c, 0),
                "leftWeight": av / a["equity"],
                "rightWeight": bv / b["equity"],
            }
        )
    return {
        "stocks": sorted(rows, key=lambda r: (-min(r["leftWeight"], r["rightWeight"]), r["code"])),
        "shared": len(shared),
        "total": len(names),
        "overlap": fsum(min(r["leftWeight"], r["rightWeight"]) for r in rows) if x and y else None,
    }


def combined(a, b):
    return {
        "equity": money(a["equity"] + b["equity"]),
        **{k: money(a[k] + b[k]) for k in AMOUNTS},
        **{k: a[k] + b[k] for k in COUNTS},
    }


def path(a, b, days):
    base = days[0]
    opening = [leg.closes[base]["equity"] for leg in (a, b)]
    opening.append(money(sum(opening)))
    peaks = opening.copy()
    previous = opening
    index = a.closes[base]["index"]
    rows = []
    for day in days[1:]:
        x, y = a.closes[day], b.closes[day]
        current = [x, y, combined(x, y)]
        row = {
            "day": day,
            "benchmark": x["index"] / a.closes[base]["index"] - 1,
            "indexChange": x["index"] / index - 1,
            **holdings(x, y),
        }
        for i, key in enumerate(ACCOUNTS):
            point = current[i]
            equity = point["equity"]
            peaks[i] = max(peaks[i], equity)
            row[key] = {
                "equity": equity,
                "change": equity / previous[i] - 1,
                "net": equity / opening[i] - 1,
                "drawdown": 1 - equity / peaks[i],
                **{k: point[k] for k in (*AMOUNTS, *COUNTS)},
            }
        previous = [p["equity"] for p in current]
        index = x["index"]
        rows.append(row)
    return opening, rows


def performance(base, opening, rows, key):
    curve = [(r["day"], r[key]["equity"]) for r in rows]
    risk = drawdowns(curve, opening, base)
    end = rows[-1][key]
    return {
        "opening": opening,
        "closing": end["equity"],
        "net": end["net"],
        "pnl": money(end["equity"] - opening),
        "excess": end["net"] - rows[-1]["benchmark"],
        "drawdown": risk["maximum"],
        "peak": risk["peakAt"],
        "trough": risk["troughAt"],
        "recovered": risk["recoveredAt"],
        **{k: money(fsum(r[key][k] for r in rows)) for k in AMOUNTS},
        **{k: sum(r[key][k] for r in rows) for k in COUNTS},
    }


def joint_risk(rows):
    joint = longest = streak = losses = below = 0
    depth = 0.0
    deepest = None
    for row in rows:
        pair = [row[k] for k in ("left", "right")]
        losses += all(p["change"] < 0 for p in pair)
        below += all(p["change"] < row["indexChange"] - 1e-12 for p in pair)
        shared = min(p["drawdown"] for p in pair)
        if shared > depth:
            depth, deepest = shared, row["day"]
        streak = streak + 1 if shared > 0 else 0
        longest = max(longest, streak)
        joint += shared > 0
    invested = [r for r in rows if r["overlap"] is not None]
    peak = max(invested, key=lambda r: r["overlap"], default=None)
    return {
        "bothDown": losses,
        "bothBehind": below,
        "underwater": joint,
        "longest": longest,
        "jointDepth": depth,
        "deepest": deepest,
        "invested": len(invested),
        "sharedDays": sum(r["shared"] > 0 for r in invested),
        "meanOverlap": fmean(r["overlap"] for r in invested) if invested else None,
        "peakOverlap": peak["overlap"] if peak else None,
        "peakDay": peak["day"] if peak and peak["shared"] else None,
    }


def dependence(rows, active):
    result = {"active": active, "rho": None, "excessRho": None}
    if not min(active):
        return {**result, "reason": "双方全程空仓" if not max(active) else "一方全程空仓"}
    if len(rows) < MIN_DAYS:
        return {**result, "reason": f"共同收益日不足 {MIN_DAYS} 日"}
    if min(active) < MIN_ACTIVE:
        return {**result, "reason": f"单侧持仓或成交不足 {MIN_ACTIVE} 日"}
    returns = [[r[k]["change"] for k in ("left", "right", "combined")] for r in rows]
    sample = PortfolioMoments(returns)
    rho = sample.correlation(0, 1)
    if rho is None:
        return {**result, "reason": "一方日收益没有波动"}
    excess = [[r[k]["change"] - r["indexChange"] for k in ("left", "right")] for r in rows]
    return {
        **result,
        "rho": rho,
        "excessRho": PortfolioMoments(excess).correlation(0, 1),
        "dailyVol": sample.daily_vol.tolist(),
    }


def same_path(a, b, days):
    # A revision can produce the exact same positions and fills despite different source code.
    return all(
        a.closes[d]["holdings"] == b.closes[d]["holdings"]
        and a.closes[d]["equity"] == b.closes[d]["equity"]
        and (d == days[0] or a.closes[d]["trades"] == b.closes[d]["trades"])
        for d in days
    )


def compare(a, b, *, since=None):
    days = common(a, b, since=since)
    holdings(a.closes[days[0]], b.closes[days[0]])
    opening, rows = path(a, b, days)
    active = [sum(leg.closes[d]["active"] for d in days[1:]) for leg in (a, b)]
    books = {key: performance(days[0], start, rows, key) for key, start in zip(ACCOUNTS, opening, strict=True)}
    improvement = min(books["left"]["drawdown"], books["right"]["drawdown"]) - books["combined"]["drawdown"]
    return {
        "base": days[0],
        "end": days[-1],
        "days": len(rows),
        "benchmark": rows[-1]["benchmark"],
        "leftWeight": opening[0] / opening[2],
        "reduction": improvement,
        "samePath": same_path(a, b, days),
        **books,
        "risk": joint_risk(rows),
        "dependence": dependence(rows, active),
        "rows": rows,
    }
