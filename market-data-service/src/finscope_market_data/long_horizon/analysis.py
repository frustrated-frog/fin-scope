"""Identical dates and prior closes for every strategy, control, cost case and benchmark."""
from collections import Counter
from datetime import date
from statistics import median

import numpy as np

from .protocol import CAPITAL, CANDIDATES, FIRST_SIGNAL, VERSION
from .signals import LABELS
from .statistics import MIN_MONTHS, change, drawdown, intervals, monthly_excess, paired_tests, rolling

EVENT_COUNTERS = ("fills", "requested", "partial", "rejected", "stale", "longGaps", "writeDowns",
                  "actions", "unresolved", "basisGaps", "NO_OPEN", "BELOW_LOT", "NO_VOLUME",
                  "LIMIT", "T_PLUS_ONE", "CASH", "CAPACITY", "RISK")
ISSUES = ("UNVERIFIED", "CONFLICT", "UNEXPLAINED", "WRITE_DOWN", "BASIS_GAP")


def wealth(path):
    return [path.capital] + [r["equity"] for r in path.account.curve]


def totals(points):
    return {k: sum(p.get(k, 0) for p in points) for k in EVENT_COUNTERS}


def attribution(path, start, end, opening):
    pnl = Counter()
    for changes in path.account.contributions[start:end]:
        pnl.update(changes)
    ranked = sorted(pnl.items(), key=lambda item: (-item[1], item[0]))
    if abs(sum(pnl.values()) - (path.account.curve[end - 1]["equity"] - opening)) > .02:
        raise ValueError(f"{path.key} 分段损益与账本不平")
    leaders = [dict(code=code, pnl=round(value, 2), contribution=value / opening)
               for code, value in ranked if value > 0][:3]
    laggards = [dict(code=code, pnl=round(value, 2), contribution=value / opening)
                for code, value in reversed(ranked) if value < 0][:3]
    return dict(leaders=leaders, laggards=laggards)


def performance(path, start, end, nav, *, detail=False):
    rows = path.account.curve[start:end]
    opening = nav[start]
    values = nav[start:end + 1]
    net = change(nav, start, end)
    charges = sum(p.get("fees", 0.) for p in rows)
    slippage = sum(p.get("slippage", 0.) for p in rows)
    counters = totals(rows)
    pending = counters["unresolved"] + counters["writeDowns"] + counters["longGaps"] + rows[-1].get("stale", 0)
    result = dict(net=net, drawdown=drawdown(values), pending=pending, fills=counters["fills"],
                  exposure=sum(p["exposure"] for p in rows) / len(rows), costRate=(charges + slippage) / opening)
    if not detail:
        return result
    prior_day = path.account.curve[start - 1]["day"] if start else FIRST_SIGNAL
    span = (date.fromisoformat(rows[-1]["day"]) - date.fromisoformat(prior_day)).days
    distributions = rows[-1]["receivable"] - (path.account.curve[start - 1]["receivable"] if start else 0.)
    issues = [e for e in path.account.events if e["kind"] in ISSUES and rows[0]["day"] <= e["day"] <= rows[-1]["day"]]
    issues.sort(key=lambda x: x["kind"] == "BASIS_GAP")
    return dict(result, opening=opening, closing=nav[end], fees=round(charges, 2), slippage=round(slippage, 2),
                receivable=round(distributions, 2), turnover=sum(p["turnover"] for p in rows),
                maxWeight=max(p["largest"] for p in rows), averageHoldings=sum(p["holdings"] for p in rows) / len(rows),
                annualized=(1 + net) ** (365.25 / span) - 1 if span >= 365 else None,
                counts=counters, issues=issues[:10], **attribution(path, start, end, opening))


def comparisons(days, index, passive, start, end):
    return dict(start=days[start], end=days[end - 1], days=end - start, offset=start, until=end,
                benchmark=change(index, start, end), passive=change(passive, start, end),
                benchmarkDrawdown=drawdown(index[start:end + 1]), passiveDrawdown=drawdown(passive[start:end + 1]))


def window(paths, values, start, end):
    base = performance(paths[0], start, end, values[0], detail=True)
    stress, peers, unresolved = {}, [], 0
    for path, nav in zip(paths[1:], values[1:], strict=True):
        result = performance(path, start, end, nav)
        if path.peer is not None:
            peers.append(result["net"])
            unresolved += int(result["pending"] > 0)
        else:
            stress[path.case] = dict(result, capital=path.capital)
    if peers:
        matched = dict(count=len(peers), median=median(peers), wins=sum(base["net"] > v for v in peers),
                       low=min(peers), high=max(peers), pending=unresolved)
        base.update(matched=matched, stress=stress)
    return base


def gate(key, windows, periods, test):
    if key not in CANDIDATES:
        return dict(state="CONTROL", reasons=[], significant=False)
    if "holdout" not in periods or "validation" not in periods:
        return dict(state="INCOMPLETE", reasons=["验证或留出段未完成"], significant=False)
    hold, reference = windows["holdout"], periods["holdout"]
    passive, stress = reference["passive"], hold["stress"]
    checks = [
        (test["months"] >= MIN_MONTHS, "完整留出月份少于 18"),
        (windows["validation"]["net"] > periods["validation"]["passive"], "验证段落后被动对照"),
        (hold["net"] > 0, "留出净收益未转正"),
        (hold["net"] > passive, "留出未领先被动对照"),
        (hold["net"] > hold["matched"]["median"], "留出未领先配对中位数"),
        (stress["friction"]["net"] > passive, "双倍摩擦未领先被动"),
        (stress["delay"]["net"] > passive, "晚一天成交未领先被动"),
        (hold["drawdown"] >= reference["passiveDrawdown"], "留出回撤深于被动"),
        (not windows["full"]["pending"], "存在未核权益或持仓估值异常"),
        (not any(stress[k]["pending"] for k in ("friction", "delay")), "压力回放存在待核事项"),
        (key != "L4", "历史估值缺失可能与退市有关，仅作探索"),
    ]
    reasons = [text for passed, text in checks if not passed]
    significant = test["adjusted"] is not None and test["adjusted"] < .05 and test["lower"] > 0
    return dict(state="EXPLORATORY" if key == "L4" else "REJECT" if reasons else "OBSERVE",
                reasons=reasons, significant=significant)


def analyze(tape, runs):
    first = tape.days.index(FIRST_SIGNAL)
    days = tape.days[first + 1:]
    index, passive = tape.index[first:], tape.passive[first:]
    bounds = intervals(days)
    periods = {key: comparisons(days, index, passive, *interval) for key, interval in bounds.items()}
    tests = paired_tests({k: monthly_excess(days, wealth(runs[k][0]), passive) for k in CANDIDATES})
    strategies = []
    for key, paths in runs.items():
        nav = [wealth(path) for path in paths]
        if any(len(v) != len(days) + 1 or not np.all(np.isfinite(v)) or min(v) <= 0 for v in nav):
            raise ValueError(f"{key} 回放结果错期或无效")
        windows = {name: window(paths, nav, *interval) for name, interval in bounds.items()}
        test = tests.get(key)
        strategies.append(dict(key=key, name=LABELS[key], windows=windows, test=test,
                               status=gate(key, windows, periods, test), rolling=rolling(days, nav[0], index, passive),
                               equity=nav[0], signals=len(paths[0].selections)))
    return dict(version=VERSION, capital=CAPITAL, coverage=tape.coverage(), periods=periods,
                dates=[FIRST_SIGNAL, *days], index=index.tolist(), passive=passive.tolist(), strategies=strategies)
