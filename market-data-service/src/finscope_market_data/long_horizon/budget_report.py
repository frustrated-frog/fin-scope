"""Registered exposure and suspension stress checks. Read-only analysis of sealed executions."""
import argparse
from pathlib import Path
from statistics import fmean

from . import budget_study as study, factor_evidence as evidence, factor_public, income_protocol as spec
from . import participation_archive as store, risk_budget as model

SOURCE = "b431a01d29eba8bdf5b00a7005fafe1c06ae0f1b7857dbc533fb357f861e3ee6"
FAMILY = 21
KEY = dict(version=model.VERSION, study=SOURCE, plan="caf99198", family=FAMILY)


def pairs(name):
    return tuple((model.MAIN, k) for k in (*model.RULES[1:], "510300", spec.SPANS[name][2]))


def exposure(name, signals):
    scales = [s["scale"] for s in signals]
    peak = max(signals, key=lambda s: s["volatility"])
    return dict(months=len(scales), reduced=sum(s < 1 for s in scales), average=fmean(scales),
                minimum=min(scales), peak=peak["volatility"], day=peak["day"],
                required=.05 if name == "past" else -.03)


def controls(part):
    full = {k: group["base"] for k, group in part["metrics"].items()}
    limit = part["risk"]["required"]

    def passes(rows):
        return rows[model.MAIN]["drawdown"] >= rows[model.ORIGINAL]["drawdown"] + limit - 1e-12

    net = full[model.MAIN]["net"]
    return dict(drawdown=passes(full), stressDrawdown=passes(part["stress"]),
                beatsRiskBase=net > full["RISK_BASE"]["net"], beatsFixed=net > full["FIXED"]["net"])


def report(root, parent, original):
    parts = {}
    for name in spec.SPANS:
        raw = original[name]
        part = evidence.summarize(study.folder(root), name, parent["parts"][name], raw, model.RULES, pairs(name))
        part.update(risk=exposure(name, raw["signals"]), stress=raw["trials"][0]["review"],
                    prefixes=len(raw["prefixes"]))
        parts[name] = part
    return evidence.verdict(parts, model.MAIN, FAMILY, controls)


def run(root, *, check_only=False):
    parent = store.parent(root)
    directory = study.folder(root)
    original = store.read_file(directory / "report.json", study.identity(parent))
    if not original or original["digest"] != SOURCE:
        raise ValueError("波动预算账本缺失或已变化")
    study.validate(root, parent, study.source(root, parent), original["result"])
    result = report(root, parent, original["result"])
    item = store.finish(directory / "summary.json", KEY, result, check_only)
    if check_only and item["digest"] != factor_public.STUDIES[model.VERSION][1]:
        raise ValueError("仓位研究复算与展示版本不一致")
    print(item["digest"], result["passed"])
    for name, part in result["parts"].items():
        print(name, part["tests"][0], part["gates"], part["risk"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核验隔夜组合的仓位、停牌压力与全部 21 项配对比较")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
