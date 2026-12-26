"""Stop the replay at earlier year ends, then compare every historical score and account."""
import argparse
from datetime import date, datetime
import gzip
import json
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from ..research_archive import DB_NAME
from . import archive, cash_notices, forward, market, protocol, quality_accounts, quality_archive
from . import quality_inputs, quality_scores, results, verify


def path(root, through):
    return quality_archive.folder(root) / "prefixes" / (str(through) + ".json")


def identity(original, through):
    return dict(through=str(through), study=original["digest"], version=quality_archive.VERSION)


def summarize(books, signals, through):
    end = str(through)
    prefixes = {}
    for key, group in books.items():
        for case, book in group.items():
            curve = [row for row in book["curve"] if row["day"] <= end]
            if not curve or curve[-1]["day"] != end:
                raise ValueError("历史截点不在净值曲线中")
            # The terminal close of a truncated tape has no next open to schedule.
            data = dict(curve=curve, capital=book["capital"], contributions=book["contributions"][:len(curve)],
                        orders=[order for order in book["orders"] if order["day"] <= end],
                        selections=[item for item in book["selections"] if item["day"] < end])
            prefixes[f"{key}-{case}"] = sealed.digest(data)
    return dict(books=prefixes, scores=[r for r in signals if r["day"] < end])


def record(root, through):
    if through not in verify.PREFIXES:
        raise ValueError("未登记的历史截点")
    original = results.read(root, through)
    tape = market.load(root, through)
    if not original or original["study"]["coverage"]["inputDigest"] != sealed.digest(tape.sources):
        raise ValueError("截点行情与已封存的原研究不符")
    tape = cash_notices.corrected(tape)
    data, _ = quality_inputs.load(root, tape.days)
    samples = quality_scores.frames(tape, data)
    columns = {code: i for i, code in enumerate(tape.codes)}
    _, books, _ = quality_accounts.launch(tape, samples, columns, tape.days.index(protocol.FIRST_SIGNAL),
                                          len(tape.days)-1)
    material = summarize(books, [s.audit for s in samples.values()], through)
    saved = sealed.publish(path(root, through), identity(original, through), datetime.now(archive.ZONE), material)
    return dict(through=str(through), digest=saved["digest"], paths=len(material["books"]),
                signals=len(material["scores"]))


def overlap(root, days, *, align=None):
    """With a private in-memory copy, substitute only the two fields archived in both vintages."""
    matched, extra, absent, changed = 0, 0, 0, 0
    fields = {"cap": 0, "pe": 0}
    codes, exposures = set(), 0
    grid = quality_inputs.snapshot_dates(days) if align is not None else {}
    available = {d for kind, d in quality_inputs.needed(days) if kind == "ratios"}
    common = sorted(available.intersection(protocol.signals(days)))
    for day in common:
        values = (quality_inputs.read(root, "ratios", day)["result"] if align is None
                  else align["ratios", day])
        prior = archive.valuation_rows(root / archive.FOLDER / DB_NAME, day)
        if not prior:
            raise ValueError("旧估值截面缺失")
        rows, _ = prior
        extra += len(values.keys() - {r[0] for r in rows})
        for code, _, cap, pe, _ in rows:
            if code not in values:
                absent += 1
            elif (values[code][0], values[code][2]) != (cap, pe):
                changed += 1
                fields["cap"] += int(values[code][0] != cap)
                fields["pe"] += int(values[code][2] != pe)
                codes.add(code)
                if align is not None:
                    for signal, months in grid.items():
                        if day in months:
                            factors, _ = quality_scores.disclosed(align, code, signal, quality_inputs.periods(signal))
                            exposures += int(factors is not None)
                    values[code][0], values[code][2] = cap, pe
            else:
                matched += 1
    if align is not None and (extra or absent):
        raise ValueError("估值截面代码发生变化，不支持仅替换市值和市盈率")
    return dict(days=len(common), matched=matched, extra=extra, absent=absent, changed=changed,
                changedCodes=len(codes), fields=fields, disclosedPairs=exposures if align is not None else None)


def compare(root):
    baseline = forward.load_baseline(root)
    dates = results.read(root)["study"]["dates"]
    report = quality_archive.read(root, baseline, dates)
    if not report:
        raise ValueError("请先完成质量成长全期重放")
    raw = quality_archive.proof_bytes(quality_archive.folder(root), report["launches"][0]["proof"])
    books = json.loads(gzip.decompress(raw))
    checked = []
    for day in verify.PREFIXES:
        old = results.read(root, day)
        target = path(root, day)
        if not old or target.is_symlink() or not target.is_file() or target.stat().st_size > 1024**2:
            raise ValueError(f"{day} 质量成长历史截点缺失")
        saved = sealed.read(target, identity(old, day))
        current = summarize(books, report["signals"], day)
        if saved["result"] != current:
            raise ValueError(f"{day} 历史评分或交易路径变化")
        checked.append(dict(through=str(day), digest=saved["digest"], paths=len(current["books"]),
                            signals=len(current["scores"])))
    return dict(report=report["digest"], prefixes=checked, valuations=overlap(root, protocol.dates()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="截短质量成长研究或只读核验三个年末前缀")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--through", type=date.fromisoformat, choices=verify.PREFIXES)
    args = parser.parse_args()
    print(record(args.root, args.through) if args.through else compare(args.root))
