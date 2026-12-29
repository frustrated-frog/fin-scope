"""Offline cash launches, immutable daily books and prefix checks for profitable value."""
import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

from ..paper import cross_experiment_archive as sealed
from . import archive, durable as model, early_audit, earnings_limits_notices as notices, earnings_study as study
from . import factor_replay, income_archive, income_audit, income_market, income_protocol, income_review, income_scores
from . import participation_archive as store, participation_study, quality_archive, quality_prefix, replay, signals

PATHS = len(model.RULES) * len(replay.CASES)
INPUTS = "d8e19af67d044f29e42e43b996d50d09567cfb77d87a445269d7b7db5b95a73e"


def folder(root):
    return root / archive.FOLDER / model.VERSION


def identity(parent):
    policy = [model.RULES, model.BANK, replay.CASES, signals.BUFFER, signals.SLOTS, signals.WEIGHT, "whole"]
    return dict(version=model.VERSION, plan="803f7598", parent=parent["digest"], inputs=INPUTS,
                policy=sealed.digest(policy))


def validate(root, parent, parts):
    if set(parts) != set(model.SPANS):
        raise ValueError("持续盈利研究缺少区间")
    for name, part in parts.items():
        source = parent["parts"][name]
        checks, trials = part["checks"], part["trials"]
        days = [r["day"] for r in source["signals"]]
        if (checks["controls"] != len(source["launches"]) * len(replay.CASES)
                or checks["accounts"] != len(trials) * PATHS or checks["fills"] != checks["priceChecks"]
                or [r["day"] for r in part["signals"]] != days or set(part["seats"]) != set(model.RULES)
                or any([r["day"] for r in seats] != days for seats in part["seats"].values())
                or [p["through"] for p in part["prefixes"]] != list(income_audit.CUTOFFS[name])
                or any(p["paths"] != PATHS for p in part["prefixes"])):
            raise ValueError("持续盈利研究核对数量不符")
        for row, old in zip(trials, source["launches"], strict=True):
            if (row["days"] != old["days"] or row["source"] != old["proof"]
                    or row["accounts"][model.BASE] != old["accounts"][model.BASE]):
                raise ValueError("持续盈利原组合与冻结对照不符")
        quality_archive.check_books(folder(root), trials, checks, model.RULES)


def prepare(root, name, raw, prior, data, source, *, truncated=False):
    tape = study.prepare(root, raw, name)
    if not truncated and sealed.digest(tape.sources) != source["sourceDigest"]:
        raise ValueError("持续盈利研究的基础行情或权益已变化")
    history = income_scores.history(tape, prior)
    expected = [r for r in source["signals"] if r["day"] < tape.days[-1]]
    samples = factor_replay.frames(tape, history, name, expected, model.section, data)
    # Notice corrections affect settlement only, never the dividend score.
    execution = notices.apply(tape, "whole") if name == "latest" else tape
    return execution, samples, history


def prefix(root, name, raw, prior, data, source, full, audit, day):
    short, _ = early_audit.truncate(raw, {}, day)
    tape, samples, _ = prepare(root, name, short, prior, data.through(day), source, truncated=True)
    _, books, _ = study.launch(tape, samples, name, income_protocol.SPANS[name][0], day, rules=model.RULES)
    proof = quality_prefix.summarize(books, [s.audit for s in samples.values()], day)
    if proof != quality_prefix.summarize(full, audit, day):
        raise ValueError(f"{day} 删除未来数据后持续盈利评分、交易或净值改变")
    return dict(through=day, paths=len(proof["books"]), digest=sealed.digest(proof))


def exposures(books, samples):
    result = {}
    for key, group in books.items():
        rows = []
        for order, s in zip(group["base"]["selections"], samples.values(), strict=True):
            targets = order["targets"]
            if (order["day"] != s.audit["day"] or len(targets) > signals.SLOTS
                    or not set(targets).issubset(s.pools.get(key, s.prices))):
                raise ValueError(f"{key} 调仓日期或候选范围不符")
            seats = Counter(s.sectors.get(c) for c in targets)
            rows.append(dict(day=order["day"], slots=len(targets), bank=seats[model.BANK], unknown=seats[None]))
        result[key] = rows
    return result


def part(root, name, raw, prior, data, source, check_only):
    tape, samples, history = prepare(root, name, raw, prior, data, source)
    audit = [s.audit for s in samples.values()]
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", [])}
    original = income_archive.folder(root, revised=True)
    trials, checks = [], Counter()
    for row in source["launches"]:
        metrics, books, counts = study.launch(tape, samples, name, row["signal"], row["end"], rules=model.RULES)
        participation_study.check_control(original, row, books, metrics)
        if not trials:
            seats = exposures(books, samples)
        checks.update(counts)
        checks.update(controls=len(replay.CASES), dualLimits=income_review.check_limits(books, restored))
        proof = quality_archive.save_in(folder(root), books, check_only=check_only)
        trials.append(dict(proof=proof, source=row["proof"], days=row["days"], accounts=metrics))
        del books
        if len(trials) == 1 or len(trials) % 10 == 0 or len(trials) == len(source["launches"]):
            print(name, len(trials), "起点", checks["accounts"], "本账", checks["fills"], "笔成交", flush=True)
    del tape, samples
    full = store.unpack(folder(root), trials[0]["proof"])
    prefixes = [prefix(root, name, raw, prior, data, source, full, audit, day) for day in income_audit.CUTOFFS[name]]
    return dict(signals=audit, trials=trials, checks=dict(checks), prefixes=prefixes, seats=seats), history


def run(root, *, check_only=False):
    start = perf_counter()
    parent = store.parent(root)
    data, digest = model.load(root, parent)
    if digest != INPUTS:
        raise ValueError("持续盈利使用的月末估值或行业文件已经变化")
    parts, prior = {}, None
    for name in model.SPANS:
        raw, _ = income_market.history(root) if name == "middle" else income_market.latest(root)
        parts[name], prior = part(root, name, raw, prior, data, parent["parts"][name], check_only)
        del raw
        print(name, "含截断核对", parts[name]["checks"], round(perf_counter() - start, 2), "秒", flush=True)
    validate(root, parent, parts)
    item = store.finish(folder(root) / "report.json", identity(parent), parts, check_only)
    print(item["digest"], round(perf_counter() - start, 2), "秒")
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="离线复算持续盈利和估值的独立历史账户")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
