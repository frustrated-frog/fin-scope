"""Offline cash launches, immutable daily books and prefix checks for profitable value."""
import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

from ..paper import cross_experiment_archive as sealed
from . import archive, durable as model, early_audit, earnings_limits_notices as notices, earnings_study as study
from . import factor_replay, income_audit, income_market, income_scores
from . import participation_archive as store, replay, signals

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
        factor_replay.validate(folder(root), name, source, part, model.RULES)
        days = [r["day"] for r in source["signals"]]
        if (set(part["seats"]) != set(model.RULES)
                or any([r["day"] for r in seats] != days for seats in part["seats"].values())):
            raise ValueError("持续盈利研究持仓日期不符")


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
    return factor_replay.prefix(name, tape, samples, model.RULES, day, full, audit)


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
    result = factor_replay.trials(root, folder(root), name, tape, samples, source, model.RULES, check_only)
    del tape
    full = store.unpack(folder(root), result["trials"][0]["proof"])
    result["seats"] = exposures(full, samples)
    del samples
    result["prefixes"] = [prefix(root, name, raw, prior, data, source, full, result["signals"], day)
                          for day in income_audit.CUTOFFS[name]]
    return result, history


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
