"""Delete future observations and repeat all thirty paths at each registered cutoff."""
import argparse
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import early_audit, income_audit, income_market, income_notices, income_protocol as spec
from . import income_review, income_scores, participation as rules, participation_archive as store
from . import quality_prefix, replay


def identity(study):
    return dict(version="participation-cutoffs-v1", study=study["digest"],
                dates=sealed.digest(income_audit.CUTOFFS))


def prefix(root, name, raw, prior, day, full, expected):
    tape, _ = early_audit.truncate(raw, {}, day)
    tape = income_notices.apply(tape) if name == "latest" else income_review.history(root, tape)
    samples = rules.frames(tape, income_scores.history(tape, prior), name)
    scores = [sample.audit for sample in samples.values()]
    if scores != [s for s in expected if s["day"] < day]:
        raise ValueError(f"{day} 删除后续日线后市场敏感度或基础信号不同")
    start = tape.days.index(spec.SPANS[name][0])
    _, books, _ = rules.launch(name, tape, samples, start, len(tape.days) - 1)
    actual = quality_prefix.summarize(books, scores, day)
    if actual != quality_prefix.summarize(full, expected, day):
        raise ValueError(f"{day} 删除后续日线后目标、委托、持仓或权益不同")
    return dict(through=day, paths=len(actual["books"]), signals=len(scores), digest=sealed.digest(actual))


def validate(result, study):
    if set(result) != set(spec.SPANS):
        raise ValueError("截断复核缺少预定区间")
    for name, rows in result.items():
        signals = study["result"][name]["signals"]
        for row, day in zip(rows, income_audit.CUTOFFS[name], strict=True):
            if (row["through"] != day or row["paths"] != len(rules.RULES) * len(replay.CASES)
                    or row["signals"] != sum(s["day"] < day for s in signals) or len(row["digest"]) != 64):
                raise ValueError("行情参与历史截点或账户数不符")


def read(root, study):
    item = store.read_file(store.folder(root) / "cutoffs.json", identity(study), 1)
    if item:
        validate(item["result"], study)
    return item


def run(root, *, check_only=False):
    study = store.read(root, store.parent(root))
    if not study:
        raise ValueError("缺少完整行情参与研究，无法复查截点")
    raw, _ = income_market.history(root)
    prior, result = None, {}
    for name, dates in income_audit.CUTOFFS.items():
        if name == "latest":
            prior = income_scores.history(income_review.history(root, raw))
            del raw
            raw, _ = income_market.latest(root)
        part = study["result"][name]
        full = store.unpack(store.folder(root), part["trials"][0]["proof"])
        result[name] = []
        for day in dates:
            row = prefix(root, name, raw, prior, day, full, part["signals"])
            print(name, day, row["paths"], row["signals"], flush=True)
            result[name].append(row)
        del full
    validate(result, study)
    item = store.finish(store.folder(root) / "cutoffs.json", identity(study), result, check_only)
    print(item["digest"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="删除后续数据逐笔复查上涨参与账户")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
