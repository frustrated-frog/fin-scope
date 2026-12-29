"""The two fixed historical periods share a single family of nine tests."""
from collections import Counter
from functools import lru_cache
from math import isclose, isfinite

from statsmodels.stats.multitest import multipletests

from . import early_protocol as spec, early_sources, protocol, quality_evidence, statistics


def dates_for(name):
    first = spec.STARTS[name]
    return [d for d in spec.sessions() if d >= first]


def references(name):
    return early_sources.CODES if name == "quality" else early_sources.CODES[:-1]


def starts(dates):
    points = statistics.month_points(dates[1:])
    if points[-1] != len(dates) - 1 or len(points) <= 12:
        raise ValueError("跨期复验需要完整月及至少一年")
    return [("full", 0, points[-1]), *(("year", a, b) for a, b in zip(points, points[12:]))]


@lru_cache(maxsize=8)
def corrections(values):
    """The nine ordered probabilities fully determine the Holm adjustment."""
    return tuple(multipletests(values, method="holm")[1])


def adjusted(parts):
    raw = {}
    for name, pairs in spec.TESTS.items():
        comparison = parts[name]["comparison"]
        tests = comparison["tests"]
        if set(tests) != {f"{k}-{ref}" for k, ref in pairs}:
            raise ValueError("跨期比较与九项登记不一致")
        for k, ref in pairs:
            key = f"{k}-{ref}"
            test = tests[key]
            p = test["p"]
            if (test["months"] != comparison["months"] or test["block"] != statistics.BLOCK
                    or test["iterations"] != statistics.ITERATIONS or p is not None and not 0 <= p <= 1):
                raise ValueError("跨期月份、重采样设定或概率不符")
            raw[name, key] = p
    # A degenerate contrast is still reserved in the family and is not reported as significant.
    corrected = corrections(tuple(p if p is not None else 1. for p in raw.values()))
    return {k: float(v) if raw[k] is not None else None for k, v in zip(raw, corrected, strict=True)}


def correct(parts):
    for (name, key), value in adjusted(parts).items():
        parts[name]["comparison"]["tests"][key]["adjusted"] = value


def summary(name, rows):
    rules = spec.RULES[name]
    issues = Counter()
    for row in rows:
        for rule in rules:
            for case in row["accounts"][rule].values():
                issues[rule] += int(case["pending"] > 0)
    rolling = quality_evidence.rolling(rows[1:], rows[1:], rules=rules)
    return dict(rolling=rolling, pending=dict(issues), count=len(rows) - 1)


def confirm(name, part):
    dates = dates_for(name)
    nav = part["nav"]
    rules, funds = spec.RULES[name], references(name)
    rows, comparison = part["launches"], part["comparison"]
    if (part["dates"] != dates or set(nav) != set((*rules, *funds))
            or comparison["months"] != len(statistics.month_points(dates[1:])) - 1):
        raise ValueError("跨期日历、完整月或比较对象不一致")
    if any(len(nav[k]) != len(dates) for k in funds):
        raise ValueError("基准净值缺少日期")
    for row, (kind, a, b) in zip(rows, starts(dates), strict=True):
        expected = (kind, dates[a], dates[a + 1], dates[b], b - a)
        if tuple(row[k] for k in ("kind", "signal", "start", "end", "days")) != expected:
            raise ValueError("跨期现金起点错位")
        if row["references"] != {k: statistics.change(nav[k], a, b) for k in funds}:
            raise ValueError("跨期基准收益不匹配")
    for key, path in nav.items():
        if len(path) != len(dates) or not all(isfinite(v) and v > 0 for v in path):
            raise ValueError("跨期净值缺失或无效")
        if key in rules:
            book = rows[0]["accounts"][key]["base"]
            if (path[0] != protocol.CAPITAL or not isclose(statistics.change(path, 0, -1), book["net"], abs_tol=1e-10)
                    or not isclose(statistics.drawdown(path), book["drawdown"], abs_tol=1e-10)):
                raise ValueError("跨期账户与净值不一致")
    if part["years"] != quality_evidence.yearly(dates, nav) or part["summary"] != summary(name, rows):
        raise ValueError("年度或多起点汇总不符")
