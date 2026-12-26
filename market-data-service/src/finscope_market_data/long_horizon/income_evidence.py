"""All eighteen predeclared pairwise tests, including negative and inconclusive contrasts."""
from collections import Counter
from statistics import median

from statsmodels.stats.multitest import multipletests

from . import income_protocol as spec, replay, statistics


def adjusted(parts):
    raw = {}
    if set(parts) != set(spec.SPANS):
        raise ValueError("缺少登记的现金分红区间")
    for name, (_, _, _, months) in spec.SPANS.items():
        result = parts[name]["comparison"]
        pairs = [f"{k}-{v}" for k, v in spec.pairs(name)]
        if set(result["tests"]) != set(pairs) or result["months"] != months:
            raise ValueError("分红强度的固定比较或月份不一致")
        for key in pairs:
            test = result["tests"][key]
            if (test["months"] != months or test["iterations"] != statistics.ITERATIONS
                    or test["block"] != statistics.BLOCK or test["p"] is not None and not 0 <= test["p"] <= 1):
                raise ValueError("重采样条件或概率错误")
            raw[name, key] = test["p"]
    values = [1. if p is None else p for p in raw.values()]
    corrected = multipletests(values, method="holm")[1]
    return {k: float(v) if raw[k] is not None else None for k, v in zip(raw, corrected, strict=True)}


def rolling(rows):
    result = {}
    for key in spec.RULES:
        result[key] = {}
        for case in replay.CASES:
            samples = [row["accounts"][key][case] for row in rows]
            nets = [v["net"] for v in samples]
            wins = Counter()
            for row, net in zip(rows, nets, strict=True):
                for code, ref in row["references"].items():
                    wins[code] += int(net > ref)
                for other in spec.RULES:
                    wins[other] += int(net > row["accounts"][other][case]["net"])
            result[key][case] = dict(count=len(rows), median=median(nets), minimum=min(nets), maximum=max(nets),
                                     wins=dict(wins), losses=sum(n < 0 for n in nets),
                                     pending=sum(s["pending"] > 0 for s in samples),
                                     worstDrawdown=min(s["drawdown"] for s in samples))
    return result


def summary(name, rows, signals, nav, years):
    full = rows[0]
    starts = rolling(rows[1:])
    benchmark = spec.SPANS[name][2]
    targets = ("510300", benchmark)
    fund_dd = {k: statistics.drawdown(nav[k]) for k in full["references"]}
    count = starts[spec.PRIMARY]["base"]["count"]
    pending = {rule: sum(group["pending"] > 0 for r in rows for group in r["accounts"][rule].values())
               for rule in spec.RULES}
    coverage = {k: sum(s[k] for s in signals) for k in ("complete", "eligible", "payers", "missing")}
    coverage["minimum"] = min(s["complete"] for s in signals)
    gates = {case: all(full["accounts"][spec.PRIMARY][case]["net"] > full["references"][k] for k in targets)
             for case in ("base", "friction", "delay")}
    gates.update(majority=all(starts[spec.PRIMARY]["base"]["wins"][k] * 2 > count for k in targets),
                 drawdown=full["accounts"][spec.PRIMARY]["base"]["drawdown"] >= fund_dd[benchmark],
                 data=coverage["minimum"] >= 100 and not pending[spec.PRIMARY])
    omitted = {k: sum(y["omitted"][k] > y["omitted"][benchmark] for y in years) for k in spec.RULES}
    return dict(rolling=starts, pending=pending, coverage=coverage, gates=gates, passed=all(gates.values()),
                fundDrawdown=fund_dd, omitted=omitted)
