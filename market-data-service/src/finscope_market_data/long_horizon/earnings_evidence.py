"""Descriptive rolling windows and one pre-registered family of 22 monthly comparisons."""
from math import fsum, isclose, isfinite, prod

from statsmodels.stats.multitest import multipletests

from . import earnings_signals as model, income_protocol as spec, participation_risk as risk, replay, statistics

MAIN = model.PRIMARY
BASE = model.BASE
INDEX = "000300"
FUNDS = ("510300", "512890")
REFS = (INDEX, *FUNDS)
PEERS = (*model.RULES[1:], *FUNDS)
MODES = ("cash", "carry")
FAMILY = len(PEERS) * len(model.SPANS)


def returns(months, peer):
    return [m["nets"][MAIN] - m["nets"][peer] for m in months if m["complete"]]


def paired(months):
    return statistics.paired_tests({k: returns(months, k) for k in PEERS}, family=PEERS)


def adjust(parts):
    if set(parts) != set(model.SPANS):
        raise ValueError("盈利配对检验必须覆盖两个时期")
    raw = {}
    for name in model.SPANS:
        tests, rows = parts[name]["tests"], parts[name]["months"]
        if set(tests) != set(PEERS):
            raise ValueError("盈利配对检验缺少预定对照")
        for key in PEERS:
            sample, test = returns(rows, key), tests[key]
            p = test["p"]
            if (len(sample) != spec.SPANS[name][3] or test["months"] != len(sample)
                    or test["iterations"] != statistics.ITERATIONS or test["block"] != statistics.BLOCK
                    or not isclose(fsum(sample)/len(sample), test["mean"], abs_tol=1e-12, rel_tol=0)
                    or not isfinite(test["lower"]) or not isfinite(test["upper"]) or test["lower"] > test["upper"]
                    or (p is not None and not 0 < p <= 1)):
                raise ValueError("配对检验的均值、月份、区间或概率无效")
            raw[name, key] = p
    probabilities = [1. if p is None else p for p in raw.values()]
    result = multipletests(probabilities, method="holm")[1]
    for (name, key), value in zip(raw, result, strict=True):
        parts[name]["tests"][key]["adjusted"] = None if raw[name, key] is None else float(value)


def periods(name, source, data, review, seats):
    """Attach the prior close and the actual next month's results. The final stub stays separate."""
    dates = source["dates"]
    points = spec.endpoints(name, dates)
    ends = points[1:] if points[-1] == len(dates) - 1 else [*points[1:], len(dates) - 1]
    rows = []
    for m, signal, seat, a, b in zip(review["months"], data["signals"], seats, points[:len(ends)], ends, strict=True):
        if (m["start"] != dates[a+1] or m["end"] != dates[b] or m["complete"] is not (b <= points[-1])
                or dates[a] != signal["day"] or dates[a] != seat["day"] or set(m["nets"]) != set(model.RULES)
                or not all(isfinite(v) and v > -1 for v in m["nets"].values())
                or m["nets"][BASE] != statistics.change(source["nav"][BASE], a, b)):
            raise ValueError("盈利研究信号或逐月净值不符")
        nets = {**m["nets"], **{k: statistics.change(source["nav"][k], a, b) for k in REFS}}
        info = signal["current"]
        rows.append(dict(**seat, start=m["start"], end=m["end"], complete=m["complete"], nets=nets,
                         count=signal["count"], stale=signal["stale"], **info))
    for rule in model.RULES:
        total = prod(1 + m["nets"][rule] for m in rows) - 1
        full = data["trials"][0]["accounts"][rule]["base"]["net"]
        if not isclose(total, full, rel_tol=0, abs_tol=1e-10):
            raise ValueError("盈利研究按月复合不能还原全期")
    return rows


def windows(source, data, carry, months, *, rule_keys=model.RULES):
    ranges = [dict(start=r["start"], end=r["end"], references={k: r["references"][k] for k in REFS})
              for r in source["launches"][1:]]
    paths = {}
    for case in replay.CASES:
        cash = {}
        for key in rule_keys:
            rows = [risk.expected(t["accounts"][key][case]) for t in data["trials"][1:]]
            cash[key] = {k: [row[k] for row in rows] for k in ("net", "drawdown", "flagged")}
        paths[case] = dict(cash=cash, carry=carry[case])
    full_months = [m for m in months if m["complete"]]
    if len(full_months) - 11 != len(ranges):
        raise ValueError("盈利研究满十二个月的窗口数不符")
    for i, window in enumerate(ranges):
        block = full_months[i:i+12]
        if window["start"] != block[0]["start"] or window["end"] != block[-1]["end"]:
            raise ValueError("年度窗口与完整月份错位")
        for k in (*rule_keys, *REFS):
            net = prod(1 + m["nets"][k] for m in block) - 1
            actual = window["references"][k] if k in REFS else carry["base"][k]["net"][i]
            if not isclose(net, actual, rel_tol=0, abs_tol=1e-10):
                raise ValueError("完整月未能还原连续持有年度收益")
    return ranges, paths


def annual(windows, group, key=MAIN):
    row = group[key]
    refs = {k: [w["references"][k] for w in windows] for k in REFS}
    refs[BASE] = group[BASE]["net"]
    net = row["net"]
    spreads = [x - y for x, y in zip(net, refs[INDEX], strict=True)]
    wins = {k: sum(x > y for x, y in zip(net, v, strict=True)) for k, v in refs.items()}
    return dict(count=len(net), losses=sum(v < 0 for v in net), wins=wins, flagged=sum(row["flagged"]),
                low=min(net), best=max(spreads), goals=sum(v >= .5 for v in spreads))


def gates(part):
    full, refs, risk_items = part["full"], part["references"], part["risk"][MAIN]
    standard = {k: v["base"]["net"] for k, v in full.items()}
    checks = {}
    for case in ("base", "friction", "delay"):
        hurdle = max(full[BASE][case]["net"], *(refs[k]["net"] for k in FUNDS))
        checks[case] = full[MAIN][case]["net"] > hurdle
    checks["drawdown"] = full[MAIN]["base"]["drawdown"] >= full[BASE]["base"]["drawdown"]
    for mode in MODES:
        row = part["annual"][mode]
        checks[mode] = all(2 * row["wins"][k] > row["count"] for k in (BASE, *FUNDS))
    checks["both"] = standard[MAIN] > max(standard["ACCEL"], standard["PEERS"])
    checks["lag"] = standard["LAG"] > standard[BASE]
    checks["fresh"] = standard["FRESH"] > standard[BASE]
    checks["coverage"] = all(m["common"] >= 100 and m["common"] * 2 >= m["count"] for m in part["months"])
    # The post-hoc reconciliation must never silently remove a protocol failure.
    checks["clear"] = risk_items["pending"] == 0
    test = part["tests"][BASE]
    checks["significant"] = test["adjusted"] is not None and test["adjusted"] < .05 and test["mean"] > 0
    return checks
