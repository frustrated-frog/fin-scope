"""Compare two adjacent flow windows for exactly the same stocks in each dated sector."""
from collections import defaultdict
from statistics import median


def attach(frame):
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
