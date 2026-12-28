"""Read completed books to attribute the two primary paths and report every control."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from . import analysis, income_protocol as spec, participation as rules, participation_archive as store
from . import participation_audit, participation_evidence as evidence, statistics
from .participation_attribution import Attribution

FOCUS = (rules.ORIGINAL, rules.PRIMARY)
MODES = ("carry", "cash")


def identity(study, audit):
    return dict(version="participation-summary-v1", study=study["digest"], audit=audit["digest"])


def load_paths(data, dates, books, refs, fund):
    nav = dict(refs)
    paths = {}
    for key in rules.RULES:
        book = books[key]["base"]
        nav[key] = [book["capital"], *(r["equity"] for r in book["curve"])]
        metric = data["accounts"][key]["base"]
        if ([r["day"] for r in book["curve"]] != dates[1:]
                or statistics.change(nav[key], 0, -1) != metric["net"]
                or statistics.drawdown(nav[key]) != metric["drawdown"]):
            raise ValueError("行情参与日账与收益或回撤不符")
        if key in FOCUS:
            paths[key] = Attribution.build(book, dates, refs["000300"], refs["510300"], refs[fund])
    return nav, paths


def exposure(nav, points, signals):
    """Realized daily beta on complete months only. Group days using the preceding close."""
    strong = np.repeat([s["market60"] >= 0 for s in signals[:len(points)-1]], np.diff(points))
    output = {}
    changes = {k: np.diff(v[:points[-1]+1]) / v[:points[-1]] for k, v in nav.items()}
    for label, keep in (("strong", strong), ("weak", ~strong)):
        x = changes["000300"][keep]
        if len(x) < 2 or np.var(x) < 1e-12:
            output[label] = dict(days=len(x), beta={})
            continue
        x = x - x.mean()
        beta = {k: float(np.sum(x * r[keep]) / np.sum(x * x)) for k, r in changes.items()}
        output[label] = dict(days=len(x), beta=beta)
    return output


def update_risk(risk, books, trial):
    for key, group in books.items():
        for case, book in group.items():
            item = trial["accounts"][key][case]
            totals = analysis.totals(book["curve"])
            end = book["curve"][-1].get("stale", 0)
            anomalies = totals["unresolved"] + totals["writeDowns"]
            if item["pending"] != end + anomalies + totals["longGaps"]:
                raise ValueError("估值或权益待核数量与日账不符")
            risk[key].update(pending=int(item["pending"] > 0), unresolved=anomalies, endStale=end,
                             longGaps=totals["longGaps"], basisGaps=totals["basisGaps"])


def sample(nav, paths, a, b):
    nets = {k: statistics.change(v, a, b) for k, v in nav.items()}
    effects = {k: path.window(a, b)["effects"] for k, path in paths.items()}
    return dict(nets=nets, effects=effects)


def part(root, name, source, data):
    dates, fund = source["dates"], spec.SPANS[name][2]
    points = spec.endpoints(name, dates)
    refs = {k: source["nav"][k] for k in ("000300", "510300", fund)}
    risk = {k: Counter() for k in rules.RULES}
    trials = data["trials"]
    directory = store.folder(root)
    books = store.unpack(directory, trials[0]["proof"])
    nav, paths = load_paths(trials[0], dates, books, refs, fund)
    if nav[rules.ORIGINAL] != source["nav"][rules.ORIGINAL]:
        raise ValueError("行情参与对照的每日净值未还原原策略")
    update_risk(risk, books, trials[0])
    del books
    months = evidence.monthly(name, source, nav)
    for i, row in enumerate(months):
        row["effects"] = sample(nav, paths, points[i], points[i+1])["effects"]
    windows = []
    for (_, a, b), trial in zip(spec.windows(name, dates)[1:], trials[1:], strict=True):
        books = store.unpack(directory, trial["proof"])
        update_risk(risk, books, trial)
        segment = {k: v[a:b+1] for k, v in refs.items()}
        cash, links = load_paths(trial, dates[a:b+1], books, segment, fund)
        windows.append(dict(start=dates[a+1], end=dates[b], carry=sample(nav, paths, a, b),
                            cash=sample(cash, links, 0, b-a)))
        del books
    annual = {k: {mode: evidence.annual(name, windows, k, mode) for mode in MODES} for k in rules.RULES}
    effects = {k: path.window(0, len(dates)-1, details=True) for k, path in paths.items()}
    return dict(full=trials[0]["accounts"], references={k: statistics.change(v, 0, -1) for k, v in refs.items()},
                effects=effects, months=months, regimes=evidence.regimes(months, fund), windows=windows, annual=annual,
                risk={k: dict(v) for k, v in risk.items()}, exposure=exposure(nav, points, source["signals"]),
                tests=evidence.paired(name, months), checks=data["checks"])


def run(root, *, check_only=False):
    parent = store.parent(root)
    study = store.read(root, parent)
    audit = participation_audit.read(root, study) if study else None
    if not audit:
        raise ValueError("缺少完整的行情参与回放或截断复核")
    parts = {}
    for name in spec.SPANS:
        parts[name] = part(root, name, parent["parts"][name], study["result"][name])
        print(name, len(parts[name]["months"]), len(parts[name]["windows"]), flush=True)
    for (name, key), adjusted in evidence.adjust(parts).items():
        parts[name]["tests"][key]["adjusted"] = adjusted
    for name, result in parts.items():
        result["gates"] = evidence.gates(name, result)
    item = store.finish(store.folder(root) / "summary.json", identity(study, audit), parts, check_only)
    print(item["digest"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="逐日核对上涨参与账本并计算月度检验及归因")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
