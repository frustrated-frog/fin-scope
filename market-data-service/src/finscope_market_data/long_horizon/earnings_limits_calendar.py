"""Separate read-only calendar attribution, with no new strategy, pricing or significance test."""
import argparse
from pathlib import Path

from . import earnings_limits as limits, earnings_limits_replay as revision, earnings_limits_years as years
from . import earnings_signals as model, participation_archive as store

VERSION = "matched-limits-calendar-v1"


def identity(study):
    return dict(version=VERSION, parent=study["digest"])


def validate(parent, study, parts):
    if set(parts) != set(model.SPANS):
        raise ValueError("自然年归因缺少区间")
    for name in model.SPANS:
        boards = study["parts"][name]["boards"]
        if set(parts[name]) != set(boards):
            raise ValueError("自然年归因缺少核算口径")
        for mode, rows in parts[name].items():
            years.validate(rows, parent["parts"][name], boards[mode])


def read(root, parent, study):
    item = store.read_file(limits.folder(root) / "calendar.json", identity(study))
    if not item:
        return None
    validate(parent, study, item["result"])
    return dict(**identity(study), digest=item["digest"], parts=item["result"])


def run(root, *, check_only=False):
    from . import earnings_limits_public as public, earnings_public as base
    material = base.load(root)
    parent = base.primary(root, material)
    study = public.read(root, material, parent, with_calendar=False)
    if not study:
        raise ValueError("尚未生成限制对照")
    report, updated = public.sources(root, material)
    parts = {}
    for name in model.SPANS:
        parts[name] = {}
        for mode, data in public.variants(name, report, updated):
            directory = limits.folder(root) if mode == "raw" else revision.folder(root)
            books = store.unpack(directory, data["trials"][0]["proof"])
            rows = years.collect(books, data, material[1][name]["dates"])
            parts[name][mode] = rows
            del books
            print(name, mode, len(rows), "个日历区间", flush=True)
    validate(parent, study, parts)
    saved = store.finish(limits.folder(root) / "calendar.json", identity(study), parts, check_only)
    print(saved["digest"])
    return saved


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对完整持有账户的自然年与逐股损益归因")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
