"""Truncate history, compare every earlier score and holding, and reconcile relative returns."""
import argparse
from dataclasses import replace
from datetime import datetime
import gzip
import json
from pathlib import Path

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import archive, early_accounts, early_archive, early_market, early_protocol as spec
from . import early_repair, early_review, early_sources, quality_archive, quality_attribution, quality_prefix, replay

CUTOFFS = ("2018-12-28", "2019-12-31", "2020-12-31")


def truncate(tape, data, day):
    """Remove future rows, identifiers with no prior quote and even late revisions of older statements."""
    stop = tape.days.index(day) + 1
    existing = (tape.bars["close"][:stop] > 0).any(axis=0)
    codes = tuple(np.asarray(tape.codes)[existing].tolist())
    short = replace(tape, days=tape.days[:stop], codes=codes, bars=tape.bars[:stop, existing],
                    index=tape.index[:stop], passive=tape.passive[:stop],
                    actions={k: v for k, v in tape.actions.items() if k[0] <= day},
                    valuations={k: v for k, v in tape.valuations.items() if k < day}, sources={})
    inputs = {}
    for (kind, period), rows in data.items():
        if period >= day:
            continue
        if kind in ("income", "cash"):
            inputs[kind, period] = {c: r for c, r in rows.items() if r[0] and r[1] and max(r[:2]) < day}
        if kind == "ratios":
            inputs[kind, period] = rows
    return short, inputs


def signatures(audits):
    # Deleting late revisions changes only the reason for an unscored name.
    return [(s["day"], s["scoreDigest"], s.get("reports", {}).get("scoreDigest"),
             s.get("order", {}).get("scoreDigest")) for s in audits]


def prefix(root, tape, data, current, full, day):
    limited, inputs = truncate(tape, data, day)
    limited, _ = early_review.corrected(root, limited)
    columns = {code: j for j, code in enumerate(limited.codes)}
    snapshots = spec.snapshots()
    samples = {i: early_market.snapshot(limited, inputs, i, snapshots.get(d))
               for i, d in enumerate(limited.days) if d in limited.valuations}
    audit = signatures([s.audit for s in samples.values()])
    if audit != signatures([r for r in current["signals"] if r["day"] < day]):
        raise ValueError("截至历史年末的选股评分发生变化")
    checked = {}
    for name, first in spec.STARTS.items():
        if first >= day:
            continue
        _, paths, _ = early_accounts.launch(limited, samples, columns, limited.days.index(first),
                                            len(limited.days) - 1, spec.RULES[name],
                                            account_type=early_review.ReviewedAccount)
        proof = quality_prefix.summarize(paths, [], day)["books"]
        if proof != quality_prefix.summarize(full[name], [], day)["books"]:
            raise ValueError("删除后续数据后历史持仓、交易或资产变化")
        checked.update({name + "-" + k: v for k, v in proof.items()})
    return dict(through=day, paths=len(checked), signals=len(audit), codes=len(limited.codes),
                digest=sealed.digest(checked))


def outcomes(old, current):
    changed, before, after = 0, 0, 0
    details = {}
    for name, part in current["parts"].items():
        previous = old["parts"][name]
        rows = part["launches"]
        original = previous["launches"][0]["accounts"]
        details[name] = {k: v["base"]["net"] for k, v in original.items()}
        for prior, row in zip(previous["launches"], rows, strict=True):
            if any(prior[k] != row[k] for k in ("kind", "signal", "start", "end", "references")):
                raise ValueError("两个版本的比较区间或参照不同")
            for key in spec.RULES[name]:
                for case in replay.CASES:
                    a, b = prior["accounts"][key][case], row["accounts"][key][case]
                    changed += int(a["net"] != b["net"])
                    before += int(a["pending"] > 0)
                    after += int(b["pending"] > 0)
    return dict(changed=changed, pendingBefore=before, pendingAfter=after, original=details)


def books(root, part, *, revised=True):
    raw = quality_archive.proof_bytes(early_archive.folder(root, revised=revised), part["launches"][0]["proof"])
    return json.loads(gzip.decompress(raw))


def attribution(before, after):
    changes, effects = {}, {}
    for key, group in after.items():
        a, b = before[key]["base"], group["base"]
        if key != "EP_ONLY":
            effects[key] = quality_attribution.reconcile(b, after["EP_ONLY"]["base"])
        targets = sum(len(set(v["targets"]) - set(u["targets"]))
                      for u, v in zip(a["selections"], b["selections"], strict=True))
        days = sum(u["equity"] != v["equity"] for u, v in zip(a["curve"], b["curve"], strict=True))
        changes[key] = dict(targets=targets, days=days)
    return dict(changes=changes, effects=effects)


def path(root):
    return early_archive.folder(root, revised=True) / "audit.json"


def identity(current):
    return dict(version="early-audit-v1", original=current["reviewOf"], study=current["digest"])


def run(root, *, check_only=False):
    old = early_archive.read(root)
    current = early_archive.read(root, old) if old else None
    if not current:
        raise ValueError("缺少早期对照与权益核验结果")
    prices, bars = early_repair.load(root)
    data, inputs = early_sources.load(root)
    tape, _ = early_market.build(prices, bars, data, inputs)
    full = {name: books(root, part) for name, part in current["parts"].items()}
    checks = [prefix(root, tape, data, current, full, day) for day in CUTOFFS]
    parts = {name: attribution(books(root, old["parts"][name], revised=False), full[name]) for name in full}
    result = dict(prefixes=checks, parts=parts, outcomes=outcomes(old, current))
    if check_only:
        saved = sealed.read(path(root), identity(current))
        if not saved or saved["result"] != result:
            raise ValueError("跨期持仓核验重算不同")
    else:
        saved = sealed.publish(path(root), identity(current), datetime.now(archive.ZONE), result)
    print(saved["digest"], sum(c["paths"] for c in checks), sum(c["signals"] for c in checks))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="截断后续历史，复核早期信号、持仓和逐股相对损益")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
