"""Separate post-notice paths. Both integer allotments use the original month-end scores."""
import argparse
from collections import Counter
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import earnings_archive as archive, earnings_inputs as inputs, earnings_limits as limits
from . import earnings_limits_check as check, earnings_limits_notices as notices, earnings_limits_run as raw
from . import earnings_study as study, income_market, income_scores, participation_archive as store
from . import quality_archive

VERSION = "share-review-v1"


def folder(root):
    return limits.folder(root) / VERSION


def identity(report):
    terms = dict(cash=vars(notices.CASH), swap=vars(notices.SWAP), sources=notices.SOURCES, modes=notices.MODES,
                 last=notices.LAST, delist=notices.DELIST)
    return dict(version=VERSION, study=report["digest"], terms=sealed.digest(terms), plan="691166d1")


def validate(root, report, data):
    original = report["result"]["latest"]
    if set(data) != set(notices.MODES):
        raise ValueError("缺少尾数情景")
    for mode, part in data.items():
        counts = part["checks"]
        if (counts["conflicts"] != 52 or counts["deliveries"] != 30 or counts["losses"] != 20
                or counts["deliveries"] != counts["exchanges"] or counts["priceChecks"] != counts["fills"]
                or counts["changed"] + counts["unchanged"] != counts["accounts"]
                or counts["changed"] != sum(len(t["details"]) for t in part["trials"])
                or counts["accounts"] != original["checks"]["accounts"] or part["mode"] != mode
                or sealed.digest(part["seats"]) != part["trials"][0]["targetDigest"]):
            raise ValueError("换股或补录分红的账户数量不符")
        for t, prior in zip(part["trials"], original["trials"], strict=True):
            if (t["source"] != prior["proof"] or t["days"] != prior["days"]
                    or any(t["accounts"][k] != prior["accounts"][k] for k in limits.ARMS[0])):
                raise ValueError("修订账本的期限或原对照有变化")
        quality_archive.check_books(folder(root), part["trials"], counts, limits.RULES)


def read(root, report):
    item = store.read_file(folder(root) / "report.json", identity(report))
    if item:
        validate(root, report, item["result"])
    return item


def prepare(root, data, current, frozen, report):
    middle, _ = income_market.history(root)
    prior = income_scores.history(study.prepare(root, middle, "middle"))
    del middle
    latest, _ = income_market.latest(root)
    tape = study.prepare(root, latest, "latest")
    locked = frozen["result"]["latest"]
    if sealed.digest(tape.sources) != locked["sourceDigest"]:
        raise ValueError("换股重算使用的行情与首轮不同")
    history = income_scores.history(tape, prior)
    # Keep new notices out of every selection input, including trailing dividend yield.
    samples = limits.frames(tape, history, "latest", data, current["parts"]["latest"]["signals"], locked["signals"])
    if [s.audit for s in samples.values()] != report["result"]["latest"]["signals"]:
        raise ValueError("换股重算不得修改选股分数或条件")
    return samples, {m: notices.apply(tape, m) for m in notices.MODES}


def run(root, *, check_only=False):
    current = store.parent(root)
    data, manifest = inputs.load(root, current)
    frozen = archive.read(root, current, manifest)
    report = raw.read(root, frozen) if frozen else None
    if not report:
        raise ValueError("缺少未修订的限制对照")
    samples, tapes = prepare(root, data, current, frozen, report)
    by_day = {sample.audit["day"]: sample for sample in samples.values()}
    result = {m: dict(mode=m, checks=Counter(), trials=[], tape=sealed.digest(t.sources)) for m, t in tapes.items()}
    launches, original = current["parts"]["latest"]["launches"], report["result"]["latest"]["trials"]
    for i, (row, trial) in enumerate(zip(launches, original, strict=True), 1):
        old = store.unpack(limits.folder(root), trial["proof"])
        dates = [d for d in by_day if row["signal"] <= d < row["end"]]
        for mode, tape in tapes.items():
            metrics, books, counts = study.launch(tape, samples, "latest", row["signal"], row["end"],
                                                  rules=limits.RULES)
            extra, details = check.reconcile(old, books, mode)
            seats = raw.targets(books, by_day, dates)
            part = result[mode]
            if i == 1:
                part["seats"] = seats
            part["checks"].update(counts)
            part["checks"].update(extra)
            proof = quality_archive.save_in(folder(root), books, check_only=check_only)
            part["trials"].append(dict(proof=proof, source=trial["proof"], accounts=metrics, days=row["days"],
                                       targetDigest=sealed.digest(seats), details=details))
            del books
        del old
        if i == 1 or i % 10 == 0 or i == len(launches):
            print(i, "起点", {k: item["checks"]["changed"] for k, item in result.items()}, flush=True)
    validate(root, report, result)
    item = store.finish(folder(root) / "report.json", identity(report), result, check_only)
    print(item["digest"], {mode: v["checks"] for mode, v in result.items()})
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="独立重算特别分红与换股尾数的两个情景")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
