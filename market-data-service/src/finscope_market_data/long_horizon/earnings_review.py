"""Reconcile every restart, boundary mark and relative P&L before comparing strategies."""
import argparse
from collections import Counter
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import earnings_archive as archive, earnings_inputs as inputs, earnings_issues as issues
from . import earnings_signals as model, earnings_study as study, income_market, income_protocol as spec
from . import participation_archive as store, participation_risk as risk, replay, statistics, verify

VERSION = "earnings-review-v1"
PAIRS = ((model.PRIMARY, model.BASE), ("FRESH", model.PRIMARY))


def identity(report):
    return dict(version=VERSION, study=report["digest"],
                terms=sealed.digest(sorted((code, day, *row) for (code, day), row in issues.RIGHTS.items())))


def differences(books, left, right):
    """Every stock's signed difference in yuan to the cent. Includes unsettled receivables."""
    changes = Counter()
    total = 0
    for key, sign in ((left, 1), (right, -1)):
        book = books[key]["base"]
        total += sign * (verify.cents(book["curve"][-1]["equity"]) - verify.cents(book["capital"]))
        for day in book["contributions"]:
            for code, pnl in day.items():
                changes[code] += sign * verify.cents(pnl)
    if sum(changes.values()) != total:
        raise ValueError(f"{left} 与 {right} 的逐股损益未能还原差额")
    order = sorted(((code, value) for code, value in changes.items() if value), key=lambda v: (-v[1], v[0]))
    return dict(left=left, right=right, cents=total, count=len(order),
                gain=[dict(code=k, cents=v) for k, v in order if v > 0][:5],
                loss=[dict(code=k, cents=v) for k, v in reversed(order) if v < 0][:5])


def accounts(books, trial, dates, tape, columns, boundaries=()):
    if set(books) != set(model.RULES) or any(group.keys() != replay.CASES.keys() for group in books.values()):
        raise ValueError("盈利复核缺失规则或交易情景")
    items = []
    for key, group in books.items():
        for case, book in group.items():
            metric = trial["accounts"][key][case]
            risk.account(book, dates, metric, case)
            detail = issues.review(book, metric, tape, columns, boundaries=boundaries)
            if detail["marks"] or detail["rights"]:
                items.append(dict(rule=key, case=case, **detail))
    return items


def paths(books, windows, *, rule_keys=model.RULES):
    result = {}
    for case in replay.CASES:
        result[case] = {}
        for rule in rule_keys:
            rows = [risk.point(books[rule][case], a, b) for _, a, b in windows]
            result[case][rule] = {k: [r[k] for r in rows] for k in ("net", "drawdown", "flagged")}
    return result


def monthly(books, dates, points):
    stops = points if points[-1] == len(dates) - 1 else [*points, len(dates) - 1]
    curves = {}
    for k, group in books.items():
        book = group["base"]
        curves[k] = [book["capital"], *(r["equity"] for r in book["curve"])]
    return [dict(start=dates[a+1], end=dates[b], complete=b <= points[-1],
                 nets={k: statistics.change(v, a, b) for k, v in curves.items()})
            for a, b in zip(stops, stops[1:])]


def part(root, tape, name, source, data):
    if sealed.digest(tape.sources) != data["sourceDigest"]:
        raise ValueError("权益核对与原始回放来源不一致")
    directory = archive.folder(root)
    dates, trials = source["dates"], data["trials"]
    columns = {c: i for i, c in enumerate(tape.codes)}
    points = spec.endpoints(name, dates)
    windows = spec.windows(name, dates)[1:]
    full = store.unpack(directory, trials[0]["proof"])
    findings = [accounts(full, trials[0], dates, tape, columns, points)]
    carry = paths(full, windows)
    months = monthly(full, dates, points)
    relative = [differences(full, *pair) for pair in PAIRS]
    del full
    for (_, a, b), trial in zip(windows, trials[1:], strict=True):
        group = store.unpack(directory, trial["proof"])
        findings.append(accounts(group, trial, dates[a:b+1], tape, columns))
        del group
    check(name, source, data, carry)
    return dict(carry=carry, months=months, findings=findings, relative=relative)


def check(name, source, data, carry):
    risk.validate(name, source, data, carry, rule_keys=model.RULES, original=model.BASE)


def run(root, *, check_only=False):
    current = store.parent(root)
    manifest = inputs.load(root, current)[1]
    report = archive.read(root, current, manifest)
    if not report:
        raise ValueError("尚未生成盈利扩散账本")
    result = {}
    for name in model.SPANS:
        raw, _ = income_market.history(root) if name == "middle" else income_market.latest(root)
        tape = study.prepare(root, raw, name)
        del raw
        result[name] = part(root, tape, name, current["parts"][name], report["result"][name])
        del tape
        print(name, "逐日权益与年度窗口通过", flush=True)
    saved = store.finish(archive.folder(root) / "review.json", identity(report), result, check_only)
    print(saved["digest"])
    return saved


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="复核年度净值、配股、停牌估值和逐股损益")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
