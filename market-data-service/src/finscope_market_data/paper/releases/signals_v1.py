"""Released A06/A07 signal and exit definitions. New policies belong in a new module."""
from statistics import fmean
from ...research_fundamentals import FinancialHistory
from .events_v1 import active_benefits

DURATION = {"rev2": 2, "event": 5}


def inputs(panel, root, news):
    h = FinancialHistory(root, min(panel.groups), max(panel.groups))
    ranks = {key: {} for key in DURATION}
    coverage, rejected, strong, shocks = {}, {}, {}, {}
    for day, groups in panel.groups.items():
        i = panel.days.index(day)
        prev, older = panel.days[i - 1], panel.days[i - 2]
        market = panel.index[prev]["close"] / panel.index[older]["close"] - 1
        market5 = panel.index[prev]["close"] / panel.index[panel.days[i - 6]]["close"] - 1
        values = h.valuations.get(prev, {})
        names = {v[0]: c for c, v in values.items()}
        news_items, feeds = news.window(panel.days[i - 5], prev + "T15:00:00", names)
        covered = all(len(feeds[x]) >= 2 for x in panel.days[i - 3:i])
        coverage[day] = dict(covered=covered, events=sum(map(len, news_items.values())), stocks=len(names))
        bad = {c for c, ev in news_items.items() if any(n["kind"] == "重大不利" for n in ev)}
        rejected[day] = bad | {c for c, ev in news_items.items() if any(n["kind"] == "催化撤销" for n in ev)}
        strong[day] = {sector for mean, sector, _, _ in groups if mean > market5}
        reversal, events, following = [], [], {}
        for mean, sector, _, rows in groups:
            industry = fmean(r[2] for r in rows)
            for c, r5, r1, volume, _ in rows:
                if min(industry, market) <= -0.01 and r1 - min(industry, market) <= -0.02 and volume > 1.5:
                    following[c] = (r1 - industry, volume)
                prior = panel.prices[older].get(c)
                if (c in shocks and covered and c in values and "ST" not in values[c][0].upper()
                        and c not in bad and r1 > 0 and prior and panel.prices[prev][c].low >= prior.low):
                    gap, v = shocks[c]
                    reversal.append((gap, c, sector, f"冲击日相对行业 {gap:+.1%}，成交额 {v:.1f} 倍，次日企稳"))
                active = active_benefits(news_items.get(c, []), panel.days[i - 3])
                if active and r1 > max(0, industry) and r5 < .15 and volume > 1 and mean > market5:
                    n = active[-1]
                    events.append((-r1, c, sector, n["title"] + " · " + n["at"]))
        shocks = following
        for key, found in (("rev2", reversal), ("event", events)):
            ranks[key][day] = [(c, s, n) for _, c, s, n in sorted(found)]
    return ranks, {"rev2": lambda d,c,p: c in rejected[d],
                   "event": lambda d,c,p: c in rejected[d] or p["sector"] not in strong[d]}, coverage
