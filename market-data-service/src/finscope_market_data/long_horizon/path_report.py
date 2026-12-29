"""Evaluate the primary arm and the 27 predeclared comparisons. Controls cannot replace it."""
import argparse
from pathlib import Path

from . import factor_evidence as evidence, factor_public, income_protocol as spec, participation_archive as store
from . import path_scores as model, path_study as study

SOURCE = "3ee13b71242c3e573052d936083bd8c8e840c1fdbd6e9619b31fe8a686fc601f"
FAMILY = 27
SUMMARY = factor_public.STUDIES[model.VERSION][1]
KEY = dict(version=model.VERSION, study=SOURCE, plan="2e058cc5", family=FAMILY)


def pairs(name):
    return tuple((model.MAIN, k) for k in (*model.RULES[1:], "510300", spec.SPANS[name][2]))


def rolling(part):
    stats = part["annual"][model.MAIN]
    return dict(rolling=all(2 * stats[k]["winBase"] > stats[k]["count"] for k in ("cash", "carry")))


def report(root, parent, original):
    parts = {}
    for name in spec.SPANS:
        raw = original[name]
        part = evidence.summarize(study.folder(root), name, parent["parts"][name], raw, model.RULES, pairs(name))
        part["prefixes"] = len(raw["prefixes"])
        parts[name] = part
    return evidence.verdict(parts, model.MAIN, FAMILY, rolling)


def read(root):
    return evidence.read(study.folder(root), KEY, SUMMARY)


def run(root, *, check_only=False):
    parent = store.parent(root)
    original = store.read_file(study.folder(root) / "report.json", study.identity(parent))
    if not original or original["digest"] != SOURCE:
        raise ValueError("缺少已核对的价格路径历史账本")
    study.validate(root, parent, original["result"])
    result = report(root, parent, original["result"])
    item = store.finish(study.folder(root) / "summary.json", KEY, result, check_only)
    if check_only and item["digest"] != SUMMARY:
        raise ValueError("价格路径复算与展示版本不一致")
    print(item["digest"], result["passed"])
    for name, part in result["parts"].items():
        print(name, part["tests"][0], part["gates"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对跑赢频率与隔夜下尾的年度、执行压力与配对检验")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
