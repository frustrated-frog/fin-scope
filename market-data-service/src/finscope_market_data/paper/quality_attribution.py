"""Contribution of value plus ROE by dated industry, size and profitability persistence."""
from bisect import bisect_right
from collections import defaultdict
from functools import cache

from .cross_attribution import Attribution


def roe_history(history):
    by_period = defaultdict(list)
    for filing in history.versions:
        by_period[filing["code"], filing["period"]].append(filing)

    @cache
    def classify(code, day):
        cutoff = day + "T15:00:00" if day else ""
        current = history.report(code, cutoff)
        if not current or current["roe"] is None:
            return "当期 ROE 未知"
        if current["roe"] <= 0:
            return "当期 ROE 非正"
        period = current["period"]
        prior_period = str(int(period[:4])-1) + period[4:]
        rows = by_period.get((code, prior_period), ())
        index = bisect_right(rows, cutoff, key=lambda r: r["effective"])
        if not index or rows[index-1]["roe"] is None:
            return "上年同期 ROE 未知"
        return "两期 ROE 均为正" if rows[index-1]["roe"] > 0 else "当期 ROE 转正"

    return classify


def tracker(panel, days, capital):
    return Attribution(panel.facts, days, days[0], days[-1], capital,
                       groupers={"roeHistory": roe_history(panel.facts)})


def contrast(report, phases):
    result = report.result()
    left, right = (result[k] for k in ("strategy", "control"))
    groups = {}
    for name in ("stocks", "industries", "sizes", "roeHistory"):
        a, b = ({r["key"]: r["contribution"] for r in arm[name]} for arm in (left, right))
        rows = [dict(key=key, roe=a.get(key, 0.), value=b.get(key, 0.),
                     difference=a.get(key, 0.) - b.get(key, 0.)) for key in sorted(a.keys() | b.keys())]
        groups[name] = sorted(rows, key=lambda row: -abs(row["difference"]))
    decisions = [pair for day, pair in phases["decisions"].items() if day < result["end"] and all(pair)]
    return dict(result, groups=groups, decisions=len(decisions),
                residual=left["unallocated"]-right["unallocated"], leverageStatus="缺少历史可得资产负债率")
