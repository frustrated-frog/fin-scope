"""Replay the registered volatility budget against both previously sealed controls."""
import argparse
from math import isfinite
from pathlib import Path
from time import perf_counter

from ..paper import cross_experiment_archive as sealed
from . import archive, factor_replay, income_protocol as spec, participation_archive as store, path_report, path_study
from . import replay, risk_budget as model, signals


def folder(root):
    return root / archive.FOLDER / model.VERSION


def identity(parent):
    policy = [model.RULES, model.TARGET, model.LENGTH, model.YEAR, model.FIXED, model.HAIRCUT,
              signals.WEIGHT, signals.BUFFER, signals.SLOTS, replay.CASES]
    return dict(version=model.VERSION, parent=parent["digest"], path=path_report.SOURCE, plan="caf99198",
                policy=sealed.digest(policy))


def source(root, parent):
    item = store.read_file(path_study.folder(root) / "report.json", path_study.identity(parent))
    if not item or item["digest"] != path_report.SOURCE:
        raise ValueError("隔夜强度的对照账本缺失或变化")
    path_study.validate(root, parent, item["result"])
    return item["result"]


def check(root, before, name, index, tape, books, metrics):
    old = before[name]["trials"][index]
    key = model.ORIGINAL
    if (old["accounts"][key] != metrics[key]
            or store.unpack(path_study.folder(root), old["proof"])[key] != books[key]):
        raise ValueError("隔夜强势对照的执行或净值不一致")
    if index:
        return None
    days = {d: i for i, d in enumerate(tape.days)}
    codes = {c: j for j, c in enumerate(tape.codes)}
    return {k: model.stress(group["base"], tape, days, codes) for k, group in books.items()}


def validate(root, parent, before, parts):
    if set(parts) != set(spec.SPANS) or sum(p["checks"]["accounts"] for p in parts.values()) != 4080:
        raise ValueError("仓位研究缺少历史账户")
    for name, part in parts.items():
        factor_replay.validate(folder(root), name, parent["parts"][name], part, model.RULES)
        for row, old in zip(part["trials"], before[name]["trials"], strict=True):
            if row["accounts"][model.ORIGINAL] != old["accounts"][model.ORIGINAL]:
                raise ValueError("隔夜强势对照账户指标不符")
        for signal in part["signals"]:
            risk = signal["volatility"]
            if (not isfinite(risk) or risk < 0 or signal["scale"] != model.TARGET / max(risk, model.TARGET)):
                raise ValueError("月末仓位不符合预先设定的波动率规则")
        full = part["trials"][0]
        stress = full["review"]
        if set(stress) != set(model.RULES) or any(not (0 <= r["days"] <= full["days"] and 0 <= r["peak"] <= 1
                and -1 <= r["drawdown"] <= 0) for r in stress.values()):
            raise ValueError("停牌压力核对不完整")


def run(root, *, check_only=False):
    start = perf_counter()
    parent = store.parent(root)
    before = source(root, parent)

    def inspect(name, index, tape, books, metrics):
        return check(root, before, name, index, tape, books, metrics)

    parts = path_study.replay_parts(root, folder(root), parent, start, check_only=check_only,
                                    rules=model.RULES, adjust=model.adjust, inspect=inspect)
    validate(root, parent, before, parts)
    item = store.finish(folder(root) / "report.json", identity(parent), parts, check_only)
    print(item["digest"], round(perf_counter() - start, 2), "秒")
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="离线复核隔夜强度、波动预算与停牌估值压力")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
