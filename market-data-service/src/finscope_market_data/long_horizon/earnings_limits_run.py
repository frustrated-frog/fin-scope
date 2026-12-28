"""Paired constraint replay with two immutable controls and six historical cutoffs."""
import argparse
from collections import Counter
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import early_audit, earnings_archive as archive, earnings_inputs as inputs, earnings_limits as limits
from . import earnings_signals as model, earnings_study as study, income_audit, income_market
from . import income_protocol as spec, income_review, income_scores, participation_archive as store
from . import quality_archive, quality_prefix, replay


def controls(directory, original, metrics, books):
    prior = store.unpack(directory, original["proof"])
    for key in limits.ARMS[0]:
        if books[key] != prior[key] or metrics[key] != original["accounts"][key]:
            raise ValueError(f"{key} 原目标、订单、日账或权益未能逐笔复现")


def targets(books, by_day, stamps):
    totals = {}
    for key, group in books.items():
        rows = group["base"]["selections"]
        if [r["day"] for r in rows] != stamps:
            raise ValueError("行业与盈利对照的调仓日期不符")
        totals[key] = [by_day[r["day"]].describe(r["targets"], key) for r in rows]
    return totals


def prefix(root, name, raw, prior, data, source, locked, full, audit, day):
    short, _ = early_audit.truncate(raw, {}, day)
    tape = study.prepare(root, short, name)
    history = income_scores.history(tape, prior)
    samples = limits.frames(tape, history, name, data.through(day),
                            [s for s in source["signals"] if s["day"] < day],
                            [s for s in locked["signals"] if s["day"] < day])
    _, books, _ = study.launch(tape, samples, name, spec.SPANS[name][0], day, rules=limits.RULES)
    check = quality_prefix.summarize(books, [s.audit for s in samples.values()], day)
    if check != quality_prefix.summarize(full, audit, day):
        raise ValueError(f"{day} 截断后限制条件或逐日账本有变化")
    return dict(through=day, paths=len(check["books"]), signals=len(check["scores"]), digest=sealed.digest(check))


def part(root, name, raw, prior, data, source, locked, check_only):
    tape = study.prepare(root, raw, name)
    if sealed.digest(tape.sources) != locked["sourceDigest"]:
        raise ValueError("行业限制复验行情不同")
    history = income_scores.history(tape, prior)
    samples = limits.frames(tape, history, name, data, source["signals"], locked["signals"])
    by_day = {s.audit["day"]: s for s in samples.values()}
    audit = [s.audit for s in samples.values()]
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", [])}
    trials, checks, seats = [], Counter(), {}
    for row, original in zip(source["launches"], locked["trials"], strict=True):
        metrics, books, counts = study.launch(tape, samples, name, row["signal"], row["end"], rules=limits.RULES)
        controls(archive.folder(root), original, metrics, books)
        dates = [d for d in by_day if row["signal"] <= d < row["end"]]
        result = targets(books, by_day, dates)
        if not trials:
            seats = result
        checks.update(counts)
        checks.update(controls=2*len(replay.CASES), targets=len(dates)*len(limits.RULES),
                      dualLimits=income_review.check_limits(books, restored))
        proof = quality_archive.save_in(limits.folder(root), books, check_only=check_only)
        trials.append(dict(proof=proof, source=original["proof"], accounts=metrics, days=row["days"],
                           targetDigest=sealed.digest(result)))
        del books
        if len(trials) == 1 or len(trials) % 10 == 0 or len(trials) == len(locked["trials"]):
            print(name, len(trials), "起点", checks["accounts"], "本账", checks["controls"], "本对照", flush=True)
    del samples, by_day, tape
    full = store.unpack(limits.folder(root), trials[0]["proof"])
    prefixes = [prefix(root, name, raw, prior, data, source, locked, full, audit, d)
                for d in income_audit.CUTOFFS[name]]
    print(name, "截断重算通过", len(prefixes)*limits.PATHS, "条路径", flush=True)
    return dict(signals=audit, seats=seats, prefixes=prefixes, trials=trials, checks=dict(checks)), history


def validate(root, frozen, parts):
    if set(parts) != set(model.SPANS) or sum(v["checks"]["accounts"] for v in parts.values()) != 2880:
        raise ValueError("限制实验历史区间或账户不完整")
    for name, data in parts.items():
        parent = frozen["result"][name]
        trials, checks = data["trials"], data["checks"]
        if (checks["accounts"] != len(trials)*limits.PATHS or checks["controls"] != len(trials)*10
                or checks["priceChecks"] != checks["fills"]
                or checks["targets"] != len(limits.RULES)*(len(parent["signals"])+12*(len(trials)-1))
                or [s["day"] for s in data["signals"]] != [s["day"] for s in parent["signals"]]
                or trials[0]["targetDigest"] != sealed.digest(data["seats"])):
            raise ValueError("限制实验缺少核对记录")
        for cut, old in zip(data["prefixes"], parent["prefixes"], strict=True):
            if (cut["through"] != old["through"] or cut["paths"] != limits.PATHS
                    or cut["signals"] != old["signals"]):
                raise ValueError("限制实验的截断时点不同")
        for trial, old in zip(trials, parent["trials"], strict=True):
            if (trial["source"] != old["proof"] or trial["days"] != old["days"]
                    or any(trial["accounts"][k] != old["accounts"][k] for k in limits.ARMS[0])):
                raise ValueError("限制对照与未限制的组合账本错位")
        quality_archive.check_books(limits.folder(root), trials, checks, limits.RULES)


def read(root, frozen):
    item = store.read_file(limits.folder(root) / "report.json", limits.identity(frozen))
    if item:
        validate(root, frozen, item["result"])
    return item


def run(root, *, check_only=False):
    current = store.parent(root)
    data, manifest = inputs.load(root, current)
    frozen = archive.read(root, current, manifest)
    if not frozen:
        raise ValueError("缺少首轮盈利回放")
    result, prior = {}, None
    for name in model.SPANS:
        raw, _ = income_market.history(root) if name == "middle" else income_market.latest(root)
        result[name], prior = part(root, name, raw, prior, data, current["parts"][name],
                                   frozen["result"][name], check_only)
        del raw
    validate(root, frozen, result)
    item = store.finish(limits.folder(root) / "report.json", limits.identity(frozen), result, check_only)
    print(item["digest"], {n: v["checks"] for n, v in result.items()})
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="对两个组合同时执行相同的行业及盈利条件控制")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
