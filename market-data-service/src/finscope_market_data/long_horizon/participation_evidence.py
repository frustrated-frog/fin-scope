"""Separate post-month diagnostics from signal-close decisions and paired inference."""
from math import fsum, isclose, isfinite, prod
from statistics import fmean

from statsmodels.stats.multitest import multipletests

from . import income_protocol as spec, participation as rules, statistics

ORIGINAL = rules.ORIGINAL
PRIMARY = rules.PRIMARY
INDEX = "000300"
PASSIVE = "510300"


def peers(name):
    return (*rules.RULES[1:], PASSIVE, spec.SPANS[name][2])


def monthly(name, source, nav):
    dates = source["dates"]
    points = spec.endpoints(name, dates)
    output = []
    if (set(nav) != {INDEX, PRIMARY, *peers(name)}
            or any(len(v) != len(dates) or not all(isfinite(x) and x > 0 for x in v) for v in nav.values())):
        raise ValueError("行情参与完整月缺少同长度净值或对照")
    for i, (a, b) in enumerate(zip(points, points[1:])):
        signal = source["signals"][i]
        if signal["day"] != dates[a] or not isfinite(signal["market60"]):
            raise ValueError("实际月份与月初已知信号错位")
        nets = {k: statistics.change(path, a, b) for k, path in nav.items()}
        output.append(dict(start=dates[a+1], end=dates[b], market60=signal["market60"], nets=nets))
    return output


def group(rows, fund):
    nets = [row["nets"] for row in rows]
    if not nets:
        return dict(count=0, means={}, wins={}, lagWithStyle=0, interaction=None)
    means = {k: fmean(v[k] for v in nets) for k in nets[0]}
    wins = {k: sum(v[k] > v[INDEX] for v in nets) for k in rules.RULES}
    lag = sum(v[ORIGINAL] < v[INDEX] and v[fund] < v[PASSIVE] for v in nets)
    # Change attributable to applying both interventions beyond their separate differences.
    extra = means[PRIMARY] - means["UP_BETA"] - means["CUT"] + means[ORIGINAL]
    return dict(count=len(nets), means=means, wins=wins, lagWithStyle=lag, interaction=extra)


def regimes(rows, fund):
    result = {}
    for label, rising in (("up", True), ("down", False)):
        periods = [r for r in rows if (r["nets"][INDEX] > 0) == rising]
        result[label] = group(periods, fund)
        for prefix, high in (("strong", True), ("weak", False)):
            result[prefix + label.title()] = group([r for r in periods if (r["market60"] >= 0) == high], fund)
    return result


def linked(rows):
    """Exact difference versus the original over complete months, grouped by prior and realized states."""
    if not rows:
        raise ValueError("分月归因必须有完整月份")
    original = prod(1 + r["nets"][ORIGINAL] for r in rows)
    left, right = 1., original
    cells = {k: [] for k in ("strongUp", "strongDown", "weakUp", "weakDown")}
    for row in rows:
        nets = row["nets"]
        if min(nets[ORIGINAL], nets[PRIMARY]) <= -1:
            raise ValueError("归因需要正净值")
        state = ("strong" if row["market60"] >= 0 else "weak") + ("Up" if nets[INDEX] > 0 else "Down")
        right /= 1 + nets[ORIGINAL]
        cells[state].append(left * (nets[PRIMARY] - nets[ORIGINAL]) * right)
        left *= 1 + nets[PRIMARY]
    effects = {k: fsum(v) for k, v in cells.items()}
    if not isclose(fsum(effects.values()), left - original, rel_tol=0, abs_tol=1e-10):
        raise ValueError("分月归因无法还原相对原组的收益差")
    return dict(start=rows[0]["start"], end=rows[-1]["end"], original=original-1, candidate=left-1,
                effects=effects)


def paired(name, months):
    differences = {k: [r["nets"][PRIMARY] - r["nets"][k] for r in months] for k in peers(name)}
    return statistics.paired_tests(differences, family=peers(name))


def adjust(parts):
    """One family of 21. Degenerate comparisons reserve their slots without claiming a p-value."""
    if parts.keys() != spec.SPANS.keys():
        raise ValueError("行情参与校正必须包含三段历史")
    raw = {}
    for name in spec.SPANS:
        tests = parts[name]["tests"]
        if set(tests) != set(peers(name)):
            raise ValueError("行情参与预定的七个对照不完整")
        for key in peers(name):
            test = tests[key]
            if (test["months"] != spec.SPANS[name][3] or test["iterations"] != statistics.ITERATIONS
                    or test["block"] != statistics.BLOCK or test["p"] is not None and not 0 <= test["p"] <= 1):
                raise ValueError("月样本数或重采样参数无效")
            raw[name, key] = test["p"]
    values = multipletests([1. if p is None else p for p in raw.values()], method="holm")[1]
    return {k: float(v) if raw[k] is not None else None for k, v in zip(raw, values, strict=True)}


def annual(name, windows, key, mode):
    fund = spec.SPANS[name][2]
    refs = (ORIGINAL, INDEX, PASSIVE, fund)
    scores = [r[mode]["nets"] for r in windows]
    nets = [r[key] for r in scores]
    spreads = [r[key] - r[INDEX] for r in scores]
    return dict(count=len(scores), losses=sum(x < 0 for x in nets), minimum=min(nets),
                wins={k: sum(row[key] > row[k] for row in scores) for k in refs},
                goals=sum(v >= .5 for v in spreads), worst=min(spreads), best=max(spreads))


def gates(name, result):
    checks = {}
    groups = result["regimes"]
    up, down = groups["up"]["means"], groups["down"]["means"]
    checks["up"] = bool(up) and up[PRIMARY] > up[ORIGINAL]
    checks["down"] = bool(down) and down[PRIMARY] >= down[ORIGINAL]
    full = result["full"]
    checks["drawdown"] = full[PRIMARY]["base"]["drawdown"] > full[ORIGINAL]["base"]["drawdown"]
    targets = (PASSIVE, spec.SPANS[name][2])
    for case in ("base", "friction", "delay"):
        checks[case] = full[PRIMARY][case]["net"] > max(full[ORIGINAL][case]["net"],
                                                       *(result["references"][k] for k in targets))
    year = result["annual"][PRIMARY]["cash"]
    checks["majority"] = all(year["wins"][k] * 2 > year["count"] for k in (ORIGINAL, *targets))
    checks["data"] = not result["risk"][PRIMARY]["pending"]
    test = result["tests"][ORIGINAL]
    checks["significant"] = test["adjusted"] is not None and test["adjusted"] < .05 and test["mean"] > 0
    return checks
