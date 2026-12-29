"""Summaries from sealed books. No account decisions, fitted parameters or order generation."""
from collections import Counter
from math import isclose, prod
from statistics import median

from statsmodels.stats.multitest import multipletests

from . import income_protocol as spec, participation_archive as store, participation_risk as risk
from . import statistics, verify

INDEX = "000300"
BASE = spec.PRIMARY


def gates(part, primary, dividend):
    main, base = part["metrics"][primary], part["metrics"][BASE]
    standard, control = main["base"], base["base"]
    test = part["tests"][0]
    if (test["left"], test["right"]) != (primary, BASE):
        raise ValueError("配对检验的主组或对照错误")
    return dict(positive=standard["net"] > 0, beatsBase=standard["net"] > control["net"],
                beatsFunds=standard["net"] > max(part["refs"][k] for k in ("510300", dividend)),
                drawdown=standard["drawdown"] >= control["drawdown"] - .03,
                friction=main["friction"]["net"] > base["friction"]["net"],
                delay=main["delay"]["net"] > base["delay"]["net"],
                paired=test["mean"] is not None and test["mean"] > 0
                and test["adjusted"] is not None and test["adjusted"] < .05,
                reconciled=not any(part["pending"].values()))


def verdict(parts, primary, family, extra):
    adjust(parts, family)
    for name, part in parts.items():
        part["gates"] = gates(part, primary, spec.SPANS[name][2]) | extra(part)
    return dict(primary=primary, base=BASE, parts=parts,
                passed=all(all(p["gates"].values()) for p in parts.values()))


def read(folder, identity, digest):
    """Validate a published summary without loading any trading inputs or running a new study."""
    item = store.read_file(folder / "summary.json", identity)
    if not item:
        return None
    if item["digest"] != digest:
        raise ValueError("研究摘要与已核验版本不一致")
    return dict(**item["result"], **identity, digest=digest)


def contrast(months, pairs):
    samples = {(a, b): [r["nets"][a] - r["nets"][b] for r in months if r["complete"]] for a, b in pairs}
    tests = statistics.paired_tests(samples, family=pairs)
    return [dict(tests[a, b], left=a, right=b, adjusted=None) for a, b in pairs]


def adjust(parts, size):
    rows = [row for part in parts.values() for row in part["tests"]]
    if len(rows) != size:
        raise ValueError("配对检验数量与登记不符")
    corrected = multipletests([1. if r["p"] is None else r["p"] for r in rows], method="holm")[1]
    for row, value in zip(rows, corrected, strict=True):
        row["adjusted"] = None if row["p"] is None else float(value)


def periods(dates, nav, points):
    return [dict(start=dates[a+1], end=dates[b], complete=True,
                 nets={k: statistics.change(v, a, b) for k, v in nav.items()})
            for a, b in zip(points, points[1:])]


def attribution(book):
    """Reconcile every close in integer cents before ranking the largest net contributors."""
    totals, equity = Counter(), verify.cents(book["capital"])
    for row, items in zip(book["curve"], book["contributions"], strict=True):
        pnl = {c: verify.cents(x) for c, x in items.items()}
        totals.update(pnl)
        equity += sum(pnl.values())
        if verify.cents(row["equity"]) != equity:
            raise ValueError("逐日逐股归因与净值不平")
    ordered = sorted(totals.items(), key=lambda x: (-x[1], x[0]))
    return dict(gains=[[k, v / 100] for k, v in ordered if v > 0][:5],
                losses=[[k, v / 100] for k, v in reversed(ordered) if v < 0][:5])


def rolling(windows, full, trials, dates, refs):
    """Revalue uninterrupted holdings and compare to independent cash launches on identical dates."""
    rows = []
    for (_, a, b), trial in zip(windows, trials[1:], strict=True):
        if trial["days"] != b - a:
            raise ValueError("独立起点未覆盖完整十二个月")
        carry = {k: risk.point(v["base"], a, b) for k, v in full.items()}
        cash = {k: risk.expected(v["base"]) for k, v in trial["accounts"].items()}
        rows.append(dict(start=dates[a+1], end=dates[b], cash=cash, carry=carry,
                         refs={k: statistics.change(v, a, b) for k, v in refs.items()}))
    return rows


def annual(rows, rule, mode):
    values = [r[mode][rule]["net"] for r in rows]
    spreads = [v - r["refs"][INDEX] for v, r in zip(values, rows, strict=True)]
    vs_base = [v - r[mode][BASE]["net"] for v, r in zip(values, rows, strict=True)]
    return dict(count=len(rows), positive=sum(x > 0 for x in values), winBase=sum(x > 0 for x in vs_base),
                winIndex=sum(x > 0 for x in spreads), goals=sum(x >= .5 for x in spreads),
                low=min(values), median=median(values), high=max(values), best=max(spreads),
                flagged=sum(r[mode][rule]["flagged"] for r in rows))


def summarize(folder, name, source, part, rules, pairs):
    trials, dates = part["trials"], source["dates"]
    books = store.unpack(folder, trials[0]["proof"])
    metrics = trials[0]["accounts"]
    refs = {k: source["nav"][k] for k in (INDEX, "510300", spec.SPANS[name][2])}
    nav = {k: [books[k]["base"]["capital"], *(p["equity"] for p in books[k]["base"]["curve"])] for k in rules}
    for key in rules:
        for case, book in books[key].items():
            risk.account(book, dates, metrics[key][case], case)
    nav.update(refs)
    ends = spec.endpoints(name, dates)
    months = periods(dates, nav, ends)
    if ends[-1] != len(dates) - 1:
        stub = periods(dates, nav, [ends[-1], len(dates)-1])[0]
        months.append(dict(stub, complete=False))
    years = periods(dates, nav, [0, *(i for i in ends[1:] if dates[i][5:7] == "12" and i < len(dates)-1), len(dates)-1])
    for row in years:
        row["complete"] = row["start"][5:7] == "01" and row["end"][5:7] == "12" and row["end"] <= dates[ends[-1]]
    windows = rolling(spec.windows(name, dates)[1:], books, trials, dates, refs)
    reference = {k: source["launches"][0]["references"][k] for k in refs}
    for key in nav:
        expected = reference[key] if key in refs else metrics[key]["base"]["net"]
        for blocks in (months, years):
            if not isclose(prod(1 + r["nets"][key] for r in blocks) - 1, expected, abs_tol=1e-10, rel_tol=0):
                raise ValueError("分期收益与完整账本不符")
        for i, row in enumerate(windows):
            net = row["refs"][key] if key in refs else row["carry"][key]["net"]
            if not isclose(prod(1+m["nets"][key] for m in months[i:i+12])-1, net, abs_tol=1e-10, rel_tol=0):
                raise ValueError("滚动年度与连续持仓不符")
    stats = {k: {mode: annual(windows, k, mode) for mode in ("cash", "carry")} for k in rules}
    risks = {k: sum(v["pending"] > 0 for t in trials for v in t["accounts"][k].values()) for k in rules}
    return dict(start=dates[1], end=dates[-1], metrics=metrics, refs=reference, years=years, months=months,
                annual=stats, pending=risks, checks=part["checks"], tests=contrast(months, pairs),
                attribution={k: attribution(books[k]["base"]) for k in rules}, windows=windows)
