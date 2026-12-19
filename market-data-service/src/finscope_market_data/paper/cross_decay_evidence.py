"""Retrospective checks on a reconciled return path. These observations never inform an order."""

from collections import Counter
from functools import lru_cache
from math import fsum, isclose
from statistics import fmean

from ..research_panel import stock_key, valid_bar
from . import cross_decay as decay
from . import cross_environment as env
from .cross_regime_report import AXES, MIN_DAYS

INTERVALS = ("overnight", "session", "nextOpen")
BLOCK = 5


def environments(root, rows, index, cutoff):
    @lru_cache(maxsize=512)
    def read(day):
        point = env.load(root, day, cutoff)
        if point and day in index and not isclose(point["close"], index[day][1], rel_tol=1e-9):
            return None
        return point

    for row in rows:
        row["market"] = env.context(read, row["signal"], row["day"])
    return sum(bool(row["market"].get("reconstructed")) for row in rows)


def group(rows, axis, label):
    values = [r["rates"]["excess"] for r in rows if r["market"][axis] == label]
    return {
        "days": len(values),
        "share": len(values) / len(rows),
        "mean": fmean(values) if values else None,
        "contribution": fsum(values) / len(rows),
    }


def regime_change(left, right, axis):
    """A symmetric split only on common support. Keep the exact contribution of all other days."""
    groups = []
    for label in (*AXES[axis], env.UNKNOWN):
        a, b = (group(rows, axis, label) for rows in (left, right))
        row = {"label": label, "development": a, "holdout": b, "change": b["contribution"] - a["contribution"]}
        if label == env.UNKNOWN:
            row["reason"] = "环境资料不足"
        elif min(a["days"], b["days"]) < MIN_DAYS:
            row["reason"] = f"至少一段不足 {MIN_DAYS} 日"
        else:
            row["frequency"] = (b["share"] - a["share"]) * (b["mean"] + a["mean"]) / 2
            row["within"] = (b["mean"] - a["mean"]) * (b["share"] + a["share"]) / 2
        groups.append(row)

    paired = [g for g in groups if "reason" not in g]
    rest = fsum(g["change"] for g in groups if "reason" in g)
    frequency = fsum(g["frequency"] for g in paired)
    within = fsum(g["within"] for g in paired)
    delta = fmean(r["rates"]["excess"] for r in right) - fmean(r["rates"]["excess"] for r in left)
    if not isclose(rest + frequency + within, delta, abs_tol=1e-12):
        raise ValueError("市场分组与日均超额变化不符")
    return {
        "groups": groups,
        "developmentDays": sum(g["development"]["days"] for g in paired),
        "holdoutDays": sum(g["holdout"]["days"] for g in paired),
        "frequency": frequency if paired else None,
        "within": within if paired else None,
        "unmatched": rest,
    }


def observe(stock, row, following, history):
    if following is None:
        return {"reason": "区间结束，未跨段取次日开盘"}
    prices = history.get(stock_key(stock["code"]), {})
    bars = [prices.get(day) for day in (row["signal"], row["day"], following["day"])]
    if not all(isinstance(b, (tuple, list)) and len(b) >= 4 and valid_bar(b, False) for b in bars):
        return {"reason": "缺连续前复权开收盘或成交量"}
    previous, (opening, close, *_), after = bars
    session = close / opening - 1
    # Compare like-for-like ratios only. Allow one basis point for adjusted quote rounding.
    if abs(session - stock["gross"] / stock["basis"]) > 0.0001:
        return {"reason": "前复权日内涨幅与原始开收盘相差超过 1 基点"}
    return {
        "nextDay": following["day"],
        "overnight": opening / previous[1] - 1 - row["overnight"],
        "session": session - row["session"],
        "nextOpen": after[0] / opening - (1 + row["session"]) * (1 + following["overnight"]),
    }


def entries(rows, history):
    """Only actual new positions. Each horizon uses the same observations, equal by stock then by day."""
    missing = Counter()
    daily = []
    paired = 0
    for i, row in enumerate(rows):
        following = rows[i + 1] if i + 1 < len(rows) else None
        matches = []
        for stock in row["stocks"]:
            if not stock["new"]:
                continue
            item = observe(stock, row, following, history)
            stock["observation"] = item
            if "reason" in item:
                missing[item["reason"]] += 1
            else:
                matches.append(item)
        if matches:
            paired += len(matches)
            daily.append({k: fmean(o[k] for o in matches) for k in INTERVALS})
    return {
        "total": paired + missing.total(),
        "paired": paired,
        "days": len(daily),
        "missing": dict(missing),
        "mean": {k: fmean(v[k] for v in daily) if daily else None for k in INTERVALS},
    }


def remove_block(rows, best):
    values = [r["rates"]["excess"] for r in rows]
    starts = range(len(values) - BLOCK + 1)
    start = (max if best else min)(starts, key=lambda i: fsum(values[i : i + BLOCK]))
    return {
        "start": rows[start]["day"],
        "end": rows[start + BLOCK - 1]["day"],
        "mean": fmean(values[:start] + values[start + BLOCK :]),
    }


def sensitivity(left, right):
    """Omit contiguous blocks of realized daily returns. Do not rerun trading with missing dates."""
    if min(len(left), len(right)) < decay.MIN_DAYS:
        return {"reason": f"两段各需至少 {decay.MIN_DAYS} 个收益日"}
    result = {"days": BLOCK}
    for key in ("upper", "lower"):
        a = remove_block(left, best=key == "upper")
        b = remove_block(right, best=key == "lower")
        result[key] = {"development": a, "holdout": b, "delta": b["mean"] - a["mean"]}
    return result
