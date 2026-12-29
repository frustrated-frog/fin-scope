"""Compact, read-only evidence for the five-snapshot profitability experiment."""
import argparse
from pathlib import Path
from statistics import mean

from . import durable as model, durable_study as study, factor_evidence as evidence, factor_public
from . import participation_archive as store

SOURCE = "6e91729bab99345271f53993e45b3e029fa43988c1631a54851bcaa227fa2622"
SUMMARY = factor_public.STUDIES[model.VERSION][1]
PAIRS = tuple((model.MAIN, k) for k in (model.BASE, "ELIGIBLE", "VALUE", "QUALITY", "LATE", "UNBUFFERED",
                                        "510300", "512890")) + (("NO_BANK", "BASE_NO_BANK"),)
FAMILY = len(PAIRS) * len(model.SPANS)
KEY = dict(version=model.VERSION, study=SOURCE, plan="803f7598", family=FAMILY)


def nonbank(part):
    metrics = part["metrics"]
    return dict(nonbank=metrics["NO_BANK"]["base"]["net"] > metrics["BASE_NO_BANK"]["base"]["net"])


def report(root, parent, original):
    parts = {}
    for name in model.SPANS:
        raw = original[name]
        part = evidence.summarize(study.folder(root), name, parent["parts"][name], raw, model.RULES, PAIRS)
        part["seats"] = {k: {field: mean(s[field] for s in rows) for field in ("bank", "unknown", "slots")}
                         for k, rows in raw["seats"].items()}
        part["staleMonths"] = sum(s["stale"] for s in raw["signals"])
        part["prefixes"] = len(raw["prefixes"])
        parts[name] = part
    return evidence.verdict(parts, model.MAIN, FAMILY, nonbank)


def read(root):
    return evidence.read(study.folder(root), KEY, SUMMARY)


def run(root, *, check_only=False):
    parent = store.parent(root)
    original = store.read_file(study.folder(root) / "report.json", study.identity(parent))
    if not original or original["digest"] != SOURCE:
        raise ValueError("缺少已核对的持续盈利历史账本")
    study.validate(root, parent, original["result"])
    result = report(root, parent, original["result"])
    item = store.finish(study.folder(root) / "summary.json", KEY, result, check_only)
    if check_only and item["digest"] != SUMMARY:
        raise ValueError("持续盈利复算与展示版本不一致")
    print(item["digest"], result["passed"])
    for name, part in result["parts"].items():
        print(name, part["tests"][0], part["gates"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对持续盈利的成本、年度、集中度和 18 项校正检验")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
