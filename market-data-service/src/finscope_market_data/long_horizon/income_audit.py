"""Reconstruct the as-of histories and compare the entire order books at past cutoffs."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import archive, early_accounts, early_audit, income_archive, income_market, income_notices
from . import income_protocol as spec, income_review, income_scores, ledger, quality_archive
from . import quality_attribution, quality_prefix, replay

# Include two dates while positions were suspended, before either resumption could be observed.
CUTOFFS = {
    "past": ("2013-12-31", "2014-12-31", "2015-12-31", "2016-03-31", "2016-12-30",
             "2017-07-31", "2017-12-29", "2018-12-28"),
    "middle": ("2019-12-31", "2020-12-31"),
    "latest": ("2022-12-30", "2023-12-29", "2024-12-31", "2025-12-31"),
}


def path(root):
    return income_archive.folder(root, revised=True) / "audit.json"


def identity(current):
    return dict(version="income-audit-v1", original=current["reviewOf"], study=current["digest"])


def books(root, part, *, revised=True):
    proof = part["launches"][0]["proof"]
    raw = quality_archive.proof_bytes(income_archive.folder(root, revised=revised), proof)
    return json.loads(gzip.decompress(raw))


def prefix(root, name, part, full, raw, day, prior):
    tape, _ = early_audit.truncate(raw, {}, day)
    if name == "latest":
        tape = income_notices.apply(tape)
        book_type = ledger.Account
    else:
        tape = income_review.history(root, tape)
        book_type = income_review.RevisedAccount
    history = income_scores.history(tape, prior)
    samples = income_scores.frames(tape, history, name)
    audit = [s.audit for s in samples.values()]
    if audit != [s for s in part["signals"] if s["day"] < day]:
        raise ValueError(f"{day} 删除后续数据后分红或强度截面不一致")
    columns = {c: i for i, c in enumerate(tape.codes)}
    start = tape.days.index(spec.SPANS[name][0])
    _, replayed, _ = early_accounts.launch(tape, samples, columns, start, len(tape.days)-1,
                                             spec.RULES, account_type=book_type)
    actual = quality_prefix.summarize(replayed, audit, day)
    if actual != quality_prefix.summarize(full, part["signals"], day):
        raise ValueError(f"{day} 截断后的派现账户、订单或持仓不同")
    return dict(through=day, paths=len(actual["books"]), signals=len(audit), codes=len(columns),
                digest=sealed.digest(actual))


def differences(prior, current):
    old = prior["launches"]
    new = current["launches"]
    stats = Counter()
    for a, b in zip(old, new, strict=True):
        if any(a[k] != b[k] for k in ("kind", "signal", "start", "end", "references")):
            raise ValueError("分红补正不能改变起点或参照")
        for k in spec.RULES:
            for case in replay.CASES:
                x, y = a["accounts"][k][case], b["accounts"][k][case]
                stats.update(changed=int(x["net"] != y["net"]), pendingBefore=int(x["pending"] > 0),
                             pendingAfter=int(y["pending"] > 0))
        stats.update(unresolvedBefore=a["issues"]["counts"]["unresolved"],
                     unresolvedAfter=b["issues"]["counts"]["unresolved"])
    scores = sum(a["scoreDigest"] != b["scoreDigest"]
                 for a, b in zip(prior["signals"], current["signals"], strict=True))
    baseline = {k: old[0]["accounts"][k]["base"]["net"] for k in spec.RULES}
    return dict(**stats, original=baseline, scores=scores)


def attribution(original, reviewed):
    target = reviewed[spec.PRIMARY]["base"]
    changes, effects = {}, {}
    for key in spec.RULES:
        now = reviewed[key]["base"]
        old = original[key]["base"]
        replacements = []
        for a, b in zip(old["selections"], now["selections"], strict=True):
            if a["day"] != b["day"]:
                raise ValueError("两个版本选股信号日期错位")
            replacements.append(len(set(b["targets"]) - set(a["targets"])))
        changes[key] = sum(replacements)
        if key != spec.PRIMARY:
            effects[key] = quality_attribution.reconcile(target, now)
    return dict(changes=changes, effects=effects)


def run(root, *, check_only=False):
    old = income_archive.read(root)
    current = income_archive.read(root, old) if old else None
    if not current or current["inputs"] != old["inputs"]:
        raise ValueError("派现强度复验缺少同一版本的输入")
    tape, _ = income_market.history(root)
    prior = None
    result = {}
    for name, dates in CUTOFFS.items():
        if name == "latest":
            prior = income_scores.history(income_review.history(root, tape))
            del tape
            tape, _ = income_market.latest(root)
        part, first = current["parts"][name], old["parts"][name]
        full = books(root, part)
        prefixes = []
        for day in dates:
            prefixes.append(prefix(root, name, part, full, tape, day, prior))
            print(name, day, prefixes[-1]["signals"], prefixes[-1]["paths"], flush=True)
        changes = attribution(books(root, first, revised=False), full)
        result[name] = dict(prefixes=prefixes, review=differences(first, part), **changes)
        del full
    if check_only:
        saved = sealed.read(path(root), identity(current))
        if not saved or saved["result"] != result:
            raise ValueError("派现强度的截点或归因重算不同")
    else:
        saved = sealed.publish(path(root), identity(current), datetime.now(archive.ZONE), result)
    print(saved["digest"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="删除后续数据并核对三段历史的持仓与归因")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
