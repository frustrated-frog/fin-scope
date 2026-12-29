"""Cash starts and replay after removing all dates after each of fourteen cutoffs."""
import argparse
from pathlib import Path
from time import perf_counter

from ..paper import cross_experiment_archive as sealed
from . import archive, early_audit, earnings_limits_notices as notices, earnings_study, factor_replay as runner
from . import income_audit, income_market, income_protocol as spec, income_scores, participation_archive as store
from . import path_scores as model, replay, signals

# Measured directly from the original input tapes before any account results were calculated.
SCORES = {
    "past": "922c6f921a89f394002e96c0ced3fd9fcc2738dd0ccf185ded07b447763c1123",
    "middle": "af2167c498600f6148fd885ec05f3b9f3cd4703b95b1e25eb354c93e4b1c46a4",
    "latest": "47e3a895d75c1588ef0a6411dfe13b59e30f65619b08031b76f7acfaf3fedda6",
}


def folder(root):
    return root / archive.FOLDER / model.VERSION


def identity(parent):
    policy = [model.RULES, model.MONTHS, model.TAIL, replay.CASES, signals.BUFFER, signals.SLOTS, signals.WEIGHT, "whole"]
    return dict(version=model.VERSION, plan="2e058cc5", parent=parent["digest"], scores=SCORES,
                policy=sealed.digest(policy))


def validate(root, parent, parts):
    if set(parts) != set(spec.SPANS) or sum(p["checks"]["accounts"] for p in parts.values()) != 5440:
        raise ValueError("价格路径缺少区间或账户")
    for name, part in parts.items():
        if sealed.digest(part["signals"]) != SCORES[name]:
            raise ValueError("价格路径的封存评分不一致")
        runner.validate(folder(root), name, parent["parts"][name], part, model.RULES)


def prepare(root, name, raw, prior):
    tape = earnings_study.prepare(root, raw, runner.era(name))
    series = income_scores.history(tape, prior[0])
    return tape, (series, model.history(tape, series, prior[1]))


def inputs(name, tape, data, source, *, truncated=False):
    if not truncated and sealed.digest(tape.sources) != source["sourceDigest"]:
        raise ValueError("价格路径的基础行情或权益已变化")
    expected = [r for r in source["signals"] if r["day"] < tape.days[-1]]
    samples = runner.frames(tape, data[0], name, expected, model.section, data[1])
    if not truncated and sealed.digest([s.audit for s in samples.values()]) != SCORES[name]:
        raise ValueError("价格路径评分与事先核对结果不一致")
    execution = notices.apply(tape, "whole") if name == "latest" else tape
    return execution, samples


def prefix(root, name, raw, prior, source, full, audit, day, rules, adjust):
    short, _ = early_audit.truncate(raw, {}, day)
    tape, data = prepare(root, name, short, prior)
    execution, samples = inputs(name, tape, data, source, truncated=True)
    if adjust:
        samples = adjust(tape, samples, data[1])
    return runner.prefix(name, execution, samples, rules, day, full, audit)


def replay_parts(root, directory, parent, start, *, check_only, rules=model.RULES, adjust=None, inspect=None):
    parts, prior = {}, (None, None)
    for names, load in [(("past", "middle"), income_market.history), (("latest",), income_market.latest)]:
        raw, _ = load(root)
        tape, data = prepare(root, names[0], raw, prior)
        for name in names:
            source = parent["parts"][name]
            execution, samples = inputs(name, tape, data, source)
            if adjust:
                samples = adjust(tape, samples, data[1])
            parts[name] = runner.trials(root, directory, name, execution, samples, source, rules, check_only, inspect=inspect)
            del execution, samples
        del tape
        for name in names:
            part = parts[name]
            full = store.unpack(directory, part["trials"][0]["proof"])
            part["prefixes"] = [prefix(root, name, raw, prior, parent["parts"][name], full, part["signals"], day,
                                       rules, adjust)
                                for day in income_audit.CUTOFFS[name]]
            del full
            print(name, "含截断核对", part["checks"], round(perf_counter() - start, 2), "秒", flush=True)
        prior = data
        del raw
    return parts


def run(root, *, check_only=False):
    start = perf_counter()
    parent = store.parent(root)
    parts = replay_parts(root, folder(root), parent, start, check_only=check_only)
    validate(root, parent, parts)
    item = store.finish(folder(root) / "report.json", identity(parent), parts, check_only)
    print(item["digest"], round(perf_counter() - start, 2), "秒")
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="离线复算跑赢频率和隔夜下尾的独立历史账户")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
