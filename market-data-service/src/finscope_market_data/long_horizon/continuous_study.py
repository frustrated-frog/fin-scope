"""One initial deposit. Both changes of historical source are audited against the original cash starts."""
import argparse
from math import prod
from pathlib import Path
from time import perf_counter

from . import archive, budget_report, budget_study, continuous_market as audit, early_accounts, earnings_study
from . import income_market, income_protocol as spec, income_review, participation_archive as store, path_study
from . import quality_accounts, quality_archive, replay, risk_budget as model

VERSION = "overnight-carry-v1"
KEY = dict(version=VERSION, source=budget_report.SOURCE, plan="e9803f1d")
COUNT = len(model.RULES) * len(replay.CASES)


def folder(root):
    return root / archive.FOLDER / VERSION


def original(root, parent):
    item = store.read_file(budget_study.folder(root) / "report.json", budget_study.identity(parent))
    if not item or item["digest"] != KEY["source"]:
        raise ValueError("连续核验缺少原仓位研究")
    parts = item["result"]
    budget_study.validate(root, parent, budget_study.source(root, parent), parts)
    return parts


def check_control(root, groups, name, tape, samples, source, part):
    if name == "past":
        position = 0
        # This whole prefix must be identical before the first rollover.
        books = {rule: {case: quality_accounts.record(p) for case, p in group.items()}
                 for rule, group in groups.items()}
    else:
        position = 1
        row = source["launches"][position]
        _, books, _ = earnings_study.launch(tape, samples, name, row["signal"], row["end"], rules=model.RULES)
    trial = part["trials"][position]
    if books != store.unpack(budget_study.folder(root), trial["proof"]):
        raise ValueError(f"{name} 原有现金账户与连续核验使用的交易规则不符")
    return trial["proof"]


def run_segment(root, groups, name, parent, prior, tape, data, *, payments=None):
    source = parent["parts"][name]
    execution, samples = path_study.inputs(name, tape, data, source)
    samples = model.adjust(tape, samples, data[1])
    if [s.audit for s in samples.values()] != prior["signals"]:
        raise ValueError(f"{name} 月末评分或仓位变化")
    start, end = (tape.days.index(d) for d in spec.SPANS[name][:2])
    columns = {code: j for j, code in enumerate(tape.codes)}
    control = groups
    if payments is not None:
        payments.register(execution, start, end)
        if name == "past":
            control = quality_accounts.accounts(model.RULES, income_review.RevisedAccount)
            quality_accounts.advance(control, execution, samples, columns, start, end)
    quality_accounts.advance(groups, execution, samples, columns, start, end,
                             after_close=payments.after_close if payments is not None else None)
    proof = check_control(root, control, name, execution, samples, source, prior)
    print(name, len(samples), "个月，现金对照与连续交易完成", flush=True)
    return execution, proof


def series(refs, start):
    return {k: refs[k][start:].copy() for k in audit.REFERENCES}


def historical(root, groups, parent, prior, payments):
    raw, refs = income_market.history(root)
    tape, data = path_study.prepare(root, "past", raw, (None, None))
    del raw
    controls, states = {}, {}
    for name in ("past", "middle"):
        execution, controls[name] = run_segment(root, groups, name, parent, prior[name], tape, data, payments=payments)
        end = spec.SPANS[name][1]
        states[end] = audit.state(groups, end)
    first = tape.days.index(spec.SPANS["past"][0])
    quotes = audit.closing(execution, -1)
    first_half = audit.compact(execution, first, groups)
    return first_half, series(refs, first), quotes, data, controls, states


def verify_all(groups, tape, *, paydays=None):
    metrics, books, checks = quality_accounts.results(groups, tape, 0, len(tape.days)-1, paydays=paydays)
    columns = {c: i for i, c in enumerate(tape.codes)}
    days = {d: i for i, d in enumerate(tape.days)}
    checks["priceChecks"] = sum(early_accounts.check_prices(book, tape, days, columns)
                                for group in books.values() for book in group.values())
    restored = {(r["day"], r["code"]): r for r in tape.sources["restored"]}
    checks["dualLimits"] = income_review.check_limits(books, restored)
    if (checks["priceChecks"] != checks["fills"] or checks["accounts"] != COUNT
            or checks["accountDays"] != COUNT * (len(days)-1)
            or any(len(v["base"]["selections"]) != 167 for v in books.values())):
        raise ValueError("连续交易缺少收盘估值、价限核对或月末选股")
    return metrics, books, dict(checks)


def reset(prior):
    return {rule: {case: prod(1 + p["trials"][0]["accounts"][rule][case]["net"] for p in prior.values()) - 1
                   for case in replay.CASES} for rule in model.RULES}


def simulate(root, *, payments=None):
    parent = store.parent(root)
    prior = original(root, parent)
    groups = quality_accounts.accounts(model.RULES, income_review.RevisedAccount)
    left, refs, last, history, controls, states = historical(root, groups, parent, prior, payments)
    raw, fresh = income_market.latest(root)
    tape, data = path_study.prepare(root, "latest", raw, history)
    del raw, history
    anchor = left.days[-1]
    first = tape.days.index(anchor)
    quotes = audit.closing(tape, first)
    if audit.transfer(groups, quotes, anchor) != states[anchor]:
        raise ValueError("跨期持仓与原始收盘不符")
    execution, controls["latest"] = run_segment(root, groups, "latest", parent, prior["latest"], tape, data,
                                                payments=payments)
    right = audit.compact(execution, first, groups)
    refs = audit.references(refs, series(fresh, first))
    del tape, execution, data, fresh
    joined = audit.audit_tape(left, right, last, refs)
    del left, right
    metrics, books, checks = verify_all(groups, joined, paydays=payments.paydays if payments is not None else None)
    overlap = audit.check_join(last, quotes, books, joined.days[joined.days.index(anchor)+1])
    result = dict(metrics=metrics, checks=checks, controls=controls, handovers=states, overlap=overlap,
                  dates=list(joined.days), refs={k: v.tolist() for k, v in refs.items()}, reset=reset(prior))
    return result, books


def publish(directory, key, result, books, check_only):
    proofs = {k: quality_archive.save_in(directory, b, check_only=check_only) for k, b in books.items()}
    return store.finish(directory / "report.json", key, dict(result, proofs=proofs), check_only)


def run(root, *, check_only=False):
    start_time = perf_counter()
    result, books = simulate(root)
    item = publish(folder(root), KEY, result, books, check_only)
    print(item["digest"], result["checks"], result["overlap"], round(perf_counter() - start_time, 2), "秒")
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="一次入金连续复核 2013–2026 年六组股票配置")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
