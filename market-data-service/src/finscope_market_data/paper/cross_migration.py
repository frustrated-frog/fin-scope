"""Compare two adjacent flow windows for exactly the same stocks in each dated sector."""
from collections import defaultdict
from math import isclose, isfinite
from statistics import median


def attach(frame, *, frozen=None):
    groups = defaultdict(dict)
    for code, row in frame.items():
        industry = row.get("industry")
        amount = row.get("avg_amount_20")
        values = row.get("prior_flows")
        if (not industry or industry in ("未知", "未分类") or not values or len(values) != 6
                or not amount or amount <= 0):
            continue
        groups[industry][code] = (sum(values[:3]) / (3 * amount), sum(values[3:]) / (3 * amount))
    eligible = {name: pairs for name, pairs in groups.items() if len(pairs) >= 4}
    if frozen is not None:
        restore_strengths(eligible, frozen)
    if len(eligible) < 2:
        return None
    all_pairs = [p for pairs in eligible.values() for p in pairs.values()]
    market = [median(p[k] for p in all_pairs) for k in (0, 1)]
    sectors, stocks = [], {}
    for name, pairs in sorted(eligible.items()):
        before, after = [median(p[k] for p in pairs.values()) for k in (0, 1)]
        breadth = sum(p[1] > 0 for p in pairs.values()) / len(pairs)
        crossed = before <= market[0] and after > market[1]
        strength = after - market[1]
        sectors.append(dict(name=name, count=len(pairs), before=before, after=after,
                            breadth=breadth, crossed=crossed))
        for code, (earlier, recent) in pairs.items():
            stocks[code] = dict(industry=name, before=earlier, after=recent)
            frame[code] = dict(frame[code], migration=dict(recent=recent, sector=after, breadth=breadth,
                                                         spread=strength, crossed=crossed))
    return dict(market=market, members=len(all_pairs), stocks=stocks,
                sectors=sorted(sectors, key=lambda r: -r["after"]))


def restore_strengths(eligible, frozen):
    """Older studies kept both normalized strengths but no raw frame. Rebuild the exact saved signal."""
    stocks = frozen["stocks"]
    if {code for pairs in eligible.values() for code in pairs} != set(stocks):
        raise ValueError("原研究行业资金成分变化")
    for industry, pairs in eligible.items():
        for code, current in pairs.items():
            saved = stocks[code]
            strengths = (saved["before"], saved["after"])
            if industry != saved["industry"] or not all(map(isfinite, strengths)):
                raise ValueError(f"{code} 原研究行业或资金强度缺失")
            # A revised turnover denominator scales both windows equally. Never accept changed
            # flow direction or relative strength between windows. Use the archived floats verbatim.
            if (not all(isclose(a, b, rel_tol=1e-6) for a, b in zip(current, strengths))
                    or not isclose(current[0] * strengths[1], current[1] * strengths[0], rel_tol=1e-12)):
                raise ValueError(f"{code} 两个资金窗口与归档强度不符")
            pairs[code] = strengths
