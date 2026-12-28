"""Compact, separately sealed appendix. The HTTP reader never replays accounts or draws bootstrap samples."""
import argparse
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import earnings_evidence as ev, earnings_limits as limits, earnings_limits_audit as audit
from . import earnings_limits_calendar as calendar, earnings_limits_notices as notices
from . import earnings_limits_replay as revision, earnings_limits_run as raw
from . import earnings_limits_stats as stats, earnings_public as base, earnings_signals as model
from . import participation_archive as store

VERSION = "matched-limits-summary-v1"


def sources(root, material):
    frozen = dict(digest=material[0]["study"], result=material[2])
    report = raw.read(root, frozen)
    updated = revision.read(root, report) if report else None
    if not updated:
        raise ValueError("缺少完整的初版和公告复核限制对照")
    return report, updated


def identity(parent, report, updated):
    return dict(version=VERSION, plan="9b46e61c", review="691166d1", parent=parent["digest"],
                replay=report["digest"], revision=updated["digest"], family=stats.FAMILY)


def variants(name, report, updated):
    yield "raw", report["result"][name]
    if name == "latest":
        for mode in notices.MODES:
            yield mode, updated["result"][mode]


def board(name, source, parent, data, signals, proof, *, original):
    audit.validate(name, source, data, proof, original=original)
    full = data["trials"][0]["accounts"]
    months = stats.monthly(parent, full, proof["months"])
    windows, paths = ev.windows(source, data, proof["carry"], months, rule_keys=limits.RULES)
    if (windows != parent["windows"] or any(full[k] != parent["full"][k] for k in limits.ARMS[0])
            or any(group[k] != parent["paths"][case][mode][k] for case, sets in paths.items()
                   for mode, group in sets.items() for k in limits.ARMS[0])):
        raise ValueError("未限制对照的情景或年度与首轮不同")
    annual = {mode: {k: ev.annual(windows, paths["base"][mode], k) for k in limits.RULES} for mode in ev.MODES}
    return dict(full=full, paths=paths, annual=annual, checks=data["checks"], seats=stats.seats(data["seats"], signals),
                interaction=stats.interactions(full), risk=proof["risk"], details=data["trials"][0].get("details", []))


def derive(key, parent, source, report, updated, proof):
    if set(proof) != set(model.SPANS):
        raise ValueError("缺少限制区间")
    parts = {}
    for name in model.SPANS:
        original = report["result"][name]
        signals = original["signals"]
        boards = {variant: board(name, source[name], parent["parts"][name], data, signals, proof[name][variant],
                                 original=variant == "raw")
                  for variant, data in variants(name, report, updated)}
        if set(proof[name]) != set(boards):
            raise ValueError("限制口径或区间不符")
        parts[name] = dict(boards=boards, prefixes=original["prefixes"])
    tests = stats.adjust(parent["parts"], {name: proof[name]["raw"]["tests"] for name in model.SPANS})
    for name, rows in tests.items():
        parts[name]["tests"] = rows
    return dict(**key, parts=parts, advance=False)


def read(root, material, parent, *, with_calendar=True):
    path = limits.folder(root) / "summary.json"
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("限制研究附件路径无效")
    if not path.exists():
        return None
    report, updated = sources(root, material)
    key = identity(parent, report, updated)
    saved = store.read_file(path, key)
    if not saved:
        raise ValueError("限制研究汇总缺失")
    proof = saved["result"]
    result = derive(key, parent, material[1], report, updated, proof["evidence"])
    if sealed.digest(result) != proof["digest"]:
        raise ValueError("限制研究汇总与逐笔重建摘要不符")
    item = dict(result, createdAt=saved["createdAt"], digest=saved["digest"])
    if with_calendar:
        try:
            detail = calendar.read(root, parent, item)
            if detail:
                item["calendar"] = detail
        except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError):
            item["calendarError"] = "自然年归因未通过独立核对，已暂停显示。"
    return item


def run(root, *, check_only=False):
    material = base.load(root)
    parent = base.primary(root, material)
    report, updated = sources(root, material)
    key = identity(parent, report, updated)
    evidence = {}
    for name in model.SPANS:
        evidence[name] = {}
        for mode, data in variants(name, report, updated):
            directory = limits.folder(root) if mode == "raw" else revision.folder(root)
            proof = audit.collect(directory, name, material[1][name], data, original=mode == "raw")
            evidence[name][mode] = proof
            print(name, mode, len(data["trials"]), "账本组已核对", flush=True)
    result = derive(key, parent, material[1], report, updated, evidence)
    saved = store.finish(limits.folder(root) / "summary.json", key,
                         dict(evidence=evidence, digest=sealed.digest(result)), check_only)
    print(saved["digest"], "正文与限制分开，保留全部公告与初版口径")
    return saved


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对限制实验的完整月份、滚动年度和四十项联合检验")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
