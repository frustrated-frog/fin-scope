"""Family of forty monthly tests. The original results are read-only; revisions are descriptive."""
from math import fsum, isclose, isfinite, prod

from statsmodels.stats.multitest import multipletests

from . import earnings_evidence as original, earnings_limits as limits, earnings_signals as model
from . import income_protocol as spec, signals as ranking, statistics

FAMILY = original.FAMILY + len(limits.PAIRS)*len(model.SPANS)
PAIRS = ((limits.D, limits.B), *limits.PAIRS)


def monthly(parent, full, rows):
    result = []
    for linked, row in zip(parent["months"], rows, strict=True):
        nets = row["nets"]
        if (set(nets) != set(limits.RULES) or any(not isfinite(v) or v <= -1 for v in nets.values())
                or any(nets[key] != linked["nets"][key] for key in limits.ARMS[0])
                or any(row[k] != linked[k] for k in ("start", "end", "complete"))):
            raise ValueError("限制与原研究的月度日期或未限制对照不符")
        result.append(dict(row, nets={**nets, **{k: linked["nets"][k] for k in original.REFS}}))
    for key in limits.RULES:
        net = prod(1 + m["nets"][key] for m in result) - 1
        if not isclose(full[key]["base"]["net"], net, abs_tol=1e-10, rel_tol=0):
            raise ValueError("限制实验月度收益无法还原全期")
    return result


def differences(rows):
    return {(left, right): [m["nets"][left] - m["nets"][right] for m in rows if m["complete"]]
            for left, right in limits.PAIRS}


def paired(rows):
    tests = statistics.paired_tests(differences(rows), family=limits.PAIRS)
    # No per-era adjusted values are published.
    return [dict(tests[pair], left=pair[0], right=pair[1], adjusted=None) for pair in limits.PAIRS]


def validate(name, rows, tests):
    samples = differences(rows)
    for pair, item in zip(limits.PAIRS, tests, strict=True):
        sample, p = samples[pair], item["p"]
        if ((item["left"], item["right"]) != pair or len(sample) != spec.SPANS[name][3]
                or item["months"] != len(sample) or item["iterations"] != statistics.ITERATIONS
                or item["block"] != statistics.BLOCK or not isfinite(item["lower"]) or not isfinite(item["upper"])
                or item["lower"] > item["upper"] or item["adjusted"] is not None
                or not isclose(fsum(sample)/len(sample), item["mean"], abs_tol=1e-12, rel_tol=0)
                or (p is not None and (type(p) not in (float, int) or not 0 < p <= 1))):
            raise ValueError("限制对照配对月、均值、区间或原始概率不符")


def adjust(parent, added):
    if set(parent) != set(model.SPANS) or set(added) != set(model.SPANS):
        raise ValueError("四十项比较必须同时覆盖中段与近段")
    family = {}
    for name in model.SPANS:
        tests = parent[name]["tests"]
        if set(tests) != set(original.PEERS):
            raise ValueError("缺少首轮比较")
        for key in original.PEERS:
            family[name, limits.D, key] = dict(tests[key], left=limits.D, right=key)
        for row in added[name]:
            family[name, row["left"], row["right"]] = row.copy()
    if len(family) != FAMILY:
        raise ValueError("限制比较出现重复或缺项")
    values = [1. if row["p"] is None else row["p"] for row in family.values()]
    corrections = multipletests(values, method="holm")[1]
    for row, value in zip(family.values(), corrections, strict=True):
        row["adjusted"] = None if row["p"] is None else float(value)
    return {name: [family[name, a, b] for a, b in PAIRS] for name in model.SPANS}


def seats(sample, signals):
    if set(sample) != set(limits.RULES):
        raise ValueError("缺少限制组合席位")
    result = {}
    for key, rows in sample.items():
        _, capped, profitable = limits.POLICY[key]
        for row, signal in zip(rows, signals, strict=True):
            size, lost, top = row["size"], row["missing"], row["largest"]
            if (any(type(x) is not int for x in row.values())
                    or not 0 <= row["rising"] <= size <= ranking.SLOTS
                    or not 0 <= row["identified"] <= size - lost <= size
                    or not 0 <= top == max(lost, row["identified"]) <= size
                    or (size > lost and row["identified"] < 1)
                    or (capped and top > limits.CAP) or (profitable and row["rising"] != size)
                    or row["rising"] > signal["eligible"]):
                raise ValueError("行业与盈利限制的目标席位异常")
        result[key] = dict(months=len(rows), peak=max(r["largest"] for r in rows),
                           **{k: sum(row[k] for row in rows) for k in ("size", "missing", "rising", "largest")})
    return result


def interactions(full):
    left, cap, rise, both = limits.ARMS
    result = {}
    for i, key in enumerate(left):
        nets = [full[k]["base"]["net"] for k in (key, cap[i], rise[i], both[i])]
        result[key] = nets[3] - nets[1] - nets[2] + nets[0]
    return result
